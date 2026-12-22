import { recordIssuedApprovalCard, canonicalDecision, updateOriginalApprovalCard, updateIssuedApprovalCards } from "./approval-card-state.mjs";
import { parseApprovalSubmit } from "./approval-submit.mjs";
import { objectiveApprovalRuntimeUrl } from "./objective-approval-route.mjs";
import { existsSync, readFileSync, writeFileSync, mkdirSync, unlinkSync } from "node:fs";
import { createHash } from "node:crypto";
import { spawnSync } from "node:child_process";
import express from "express";
import JSON5 from "json5";
import {
  AgentApplication,
  CloudAdapter,
  CreateConversationOptionsBuilder,
  MemoryStorage,
} from "@microsoft/agents-hosting";
import { createAgentRequestHandler } from "@microsoft/agents-hosting-express";
import {
  buildConversationEnvelope,
  isUuid,
  loadAndSignConversationEnvelope,
  postConversationEnvelope,
  replyForRuntimeResult,
} from "./bridge-core.mjs";
import { createApprovalDecisionStore } from "./approval-decision-store.mjs";
import { buildProactiveActivity, resolveProactiveSendResult } from "./proactive-send-result.mjs";
import {
  ensureTeamsUserBootstrap,
  assertTeamsApprovalRecipientReady,
  TeamsBootstrapError,
} from "./teams-user-bootstrap.mjs";

const PORT = Number(process.env.PORT ?? 3979);
const OPENCLAW_CONFIG_PATH =
  process.env.OPENCLAW_CONFIG_PATH ?? "/run/openclaw/openclaw.json";
const RUNTIME_URL =
  process.env.JASON_RUNTIME_URL ??
  "http://jason-runtime:8080/v1/openclaw/teams/conversation";
const KEY_ID = process.env.JASON_INGRESS_KEY_ID ?? "openclaw-gateway-2";
const PRIVATE_KEY_PATH =
  process.env.JASON_INGRESS_PRIVATE_KEY_PATH ?? "/run/jason/ingress.pem";
const REQUEST_TIMEOUT_MS = Number(
  process.env.JASON_TEAMS_REQUEST_TIMEOUT_MS ?? 150000,
);
const SAFE_FAILURE_TEXT =
  "Jason could not safely process that request. No action was taken.";
const PROACTIVE_STORE_PATH = process.env.JASON_TEAMS_PROACTIVE_STORE_PATH ?? "/var/lib/jason-teams/proactive.json";
const APPROVAL_DECISION_STORE_PATH = process.env.JASON_TEAMS_APPROVAL_DECISION_STORE_PATH ?? "/var/lib/jason-teams/approval-decisions.json";
const PROACTIVE_TOKEN_FILE = nonBlank(process.env.JASON_TEAMS_PROACTIVE_TOKEN_FILE);
const PROACTIVE_TOKEN = loadProactiveToken();
const TEAMS_CATALOG_APP_ID = nonBlank(process.env.JASON_TEAMS_CATALOG_APP_ID) ?? "1b24025a-201f-439d-a4ef-e308c7f3d853";
const LEGACY_TEAMS_CATALOG_APP_IDS = (nonBlank(process.env.JASON_TEAMS_LEGACY_CATALOG_APP_IDS) ?? "686aa9d3-e41b-4af2-9fbf-74f83a7ffc32")
  .split(",")
  .map((value) => value.trim())
  .filter(Boolean);
const ACCEPTED_TEAMS_CATALOG_APP_IDS = [TEAMS_CATALOG_APP_ID, ...LEGACY_TEAMS_CATALOG_APP_IDS];
const approvalDecisions = createApprovalDecisionStore({ path: APPROVAL_DECISION_STORE_PATH });

function loadProactiveToken() {
  if (PROACTIVE_TOKEN_FILE) {
    if (!existsSync(PROACTIVE_TOKEN_FILE)) {
      throw new Error("Jason Teams proactive token file is missing");
    }
    const token = nonBlank(readFileSync(PROACTIVE_TOKEN_FILE, "utf8"));
    if (!token) {
      throw new Error("Jason Teams proactive token file is empty");
    }
    return token;
  }
  return nonBlank(process.env.JASON_TEAMS_PROACTIVE_TOKEN);
}

function loadProactiveStore() {
  if (!existsSync(PROACTIVE_STORE_PATH)) return {};
  try { return JSON.parse(readFileSync(PROACTIVE_STORE_PATH, "utf8")); } catch { return {}; }
}

function saveProactiveStore(store) {
  const dir = PROACTIVE_STORE_PATH.slice(0, PROACTIVE_STORE_PATH.lastIndexOf("/"));
  if (dir) mkdirSync(dir, { recursive: true });
  writeFileSync(PROACTIVE_STORE_PATH, JSON.stringify(store), { mode: 0o600 });
}

function storeConversationReference(context, aadObjectId, tenantId) {
  const reference = context.activity.getConversationReference();
  const identity = context.identity ?? {};
  const store = loadProactiveStore();
  store[aadObjectId.toLowerCase()] = { tenantId, reference, identity, updatedAt: new Date().toISOString() };
  saveProactiveStore(store);
}

function storeCreatedConversation(conversation, aadObjectId, tenantId) {
  const reference = conversation?.reference;
  const identity = conversation?.identity ?? {};
  const conversationId = reference?.conversation?.id;
  if (!reference || !conversationId) {
    throw new Error("Teams proactive conversation creation returned no conversation reference");
  }
  const store = loadProactiveStore();
  store[aadObjectId.toLowerCase()] = {
    tenantId,
    reference,
    identity,
    updatedAt: new Date().toISOString(),
  };
  saveProactiveStore(store);
}


function nonBlank(value) {
  return typeof value === "string" && value.trim() ? value.trim() : undefined;
}


function parseProcurementSubmit(value) {
  if (!value || typeof value !== "object") return null;
  if (nonBlank(value.kind) !== "procurement.submit") return null;
  const submissionId = nonBlank(value.submission_id);
  if (!submissionId || submissionId.length > 256) return null;

  const forbidden = new Set([
    "principal_id", "organization_id", "client_id", "capability",
    "capability_name", "provider", "provider_id", "connector",
    "connector_id", "authority_context_id", "requested_by",
  ]);
  const selections = {};
  for (const [key, raw] of Object.entries(value)) {
    if (key === "kind" || key === "submission_id") continue;
    if (forbidden.has(key)) return null;
    if (!/^[A-Za-z][A-Za-z0-9_.-]{0,63}$/.test(key)) return null;
    if (Object.keys(selections).length >= 32) return null;
    if (!["string", "number", "boolean"].includes(typeof raw)) return null;
    const normalized = String(raw).trim();
    if (normalized.length > 512) return null;
    selections[key] = normalized;
  }
  return { submissionId, selections };
}

function parseBillingDispositionSubmit(value) {
  if (!value || typeof value !== "object") return null;
  if (nonBlank(value.kind) !== "hardware.billing.disposition") return null;
  const caseKey = nonBlank(value.case_key);
  const disposition = nonBlank(value.disposition)?.toLowerCase();
  if (!caseKey || caseKey.length > 256 || !["charge_needed", "not_billable", "already_handled"].includes(disposition)) return null;
  const allowed = new Set(["kind", "case_key", "disposition"]);
  const forbidden = new Set(["principal_id", "organization_id", "client_id", "capability", "capability_name", "provider", "provider_id", "connector", "connector_id", "authority_context_id", "requested_by"]);
  for (const key of Object.keys(value)) {
    if (forbidden.has(key) || !allowed.has(key)) return null;
  }
  return { caseKey, disposition };
}

function terminalApprovalText(record) {
  if (record.state === "decided") {
    const label = record.decision === "approve" ? "Approved" : record.decision === "request_changes" ? "Changes requested" : "Denied";
    return `This approval was already decided: ${label}.`;
  }
  return "This approval decision is already being processed or its outcome is uncertain. Review the existing result before retrying.";
}

function loadOptionalOpenClawTeamsConfig() {
  if (!existsSync(OPENCLAW_CONFIG_PATH)) {
    return {};
  }
  const raw = readFileSync(OPENCLAW_CONFIG_PATH, "utf8");
  const cfg = JSON5.parse(raw);
  return cfg?.channels?.msteams ?? {};
}

function resolveEnvSecretRef(value) {
  if (
    value &&
    typeof value === "object" &&
    value.source === "env" &&
    typeof value.id === "string"
  ) {
    return nonBlank(process.env[value.id]);
  }
  return undefined;
}

function resolveCredential(value, fallbackEnvName) {
  return (
    nonBlank(process.env[fallbackEnvName]) ??
    nonBlank(value) ??
    resolveEnvSecretRef(value)
  );
}

function loadTeamsAuth() {
  // The direct Jason gateway owns its Microsoft credential through MSTEAMS_*.
  // OpenClaw config is fallback-only for transitional pilots and is not needed
  // by the production direct gateway.
  const envClientId = nonBlank(process.env.MSTEAMS_APP_ID);
  const envClientSecret = nonBlank(process.env.MSTEAMS_APP_PASSWORD);
  const envTenantId = nonBlank(process.env.MSTEAMS_TENANT_ID);

  let clientId = envClientId;
  let clientSecret = envClientSecret;
  let tenantId = envTenantId;

  if (!clientId || !clientSecret || !tenantId) {
    const teams = loadOptionalOpenClawTeamsConfig();
    clientId = clientId ?? resolveCredential(teams.appId, "MSTEAMS_APP_ID");
    clientSecret =
      clientSecret ??
      resolveCredential(teams.appPassword, "MSTEAMS_APP_PASSWORD");
    tenantId = tenantId ?? resolveCredential(teams.tenantId, "MSTEAMS_TENANT_ID");
  }

  if (!clientId || !clientSecret || !tenantId) {
    throw new Error(
      "Jason Teams gateway could not resolve Microsoft Teams credentials",
    );
  }
  if (!isUuid(clientId) || !isUuid(tenantId)) {
    throw new Error("Jason Teams gateway Microsoft identity configuration is invalid");
  }

  return { clientId, clientSecret, tenantId };
}

function cleanTeamsText(activity) {
  const raw = String(activity?.text ?? "");
  return raw.replace(/<at>.*?<\/at>\s*/gi, "").trim();
}

function activityTenantId(activity) {
  return nonBlank(activity?.channelData?.tenant?.id);
}

function activityAadObjectId(activity) {
  return nonBlank(activity?.from?.aadObjectId);
}

const PROCUREMENT_DOCUMENT_MAX_BYTES = 6 * 1024 * 1024;
const PROCUREMENT_DOCUMENT_MAX_TEXT = 48_000;
const PROCUREMENT_DOCUMENT_MAX_COUNT = 3;

function teamsFileAttachments(activity) {
  const attachments = Array.isArray(activity?.attachments) ? activity.attachments : [];
  const genericDocumentCheck = process.env.JASON_DOCUMENT_DUPLICATE_CHECK_REQUIRED === "true";
  return attachments.filter((attachment) => {
    const contentType = String(attachment?.contentType ?? "").toLowerCase();
    const content = attachment?.content;
    const downloadUrl = nonBlank(content?.downloadUrl);
    const name = nonBlank(attachment?.name) ?? nonBlank(content?.name);
    const fileType = String(content?.fileType ?? "").toLowerCase();
    return contentType === "application/vnd.microsoft.teams.file.download.info"
      && Boolean(downloadUrl)
      && Boolean(name)
      && (genericDocumentCheck || fileType === "pdf" || String(name).toLowerCase().endsWith(".pdf"));
  });
}

async function readBoundedResponse(response, maxBytes) {
  const declared = Number(response.headers.get("content-length") ?? 0);
  if (Number.isFinite(declared) && declared > maxBytes) {
    throw new Error("procurement document exceeds maximum size");
  }
  if (!response.body) throw new Error("procurement document download returned no body");
  const reader = response.body.getReader();
  const chunks = [];
  let total = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > maxBytes) {
      try { await reader.cancel(); } catch {}
      throw new Error("procurement document exceeds maximum size");
    }
    chunks.push(Buffer.from(value));
  }
  if (total < 1) throw new Error("procurement document is empty");
  return Buffer.concat(chunks, total);
}

function extractPdfText(bytes, ordinal) {
  const tempPath = `/tmp/jason-procurement-${process.pid}-${Date.now()}-${ordinal}.pdf`;
  try {
    writeFileSync(tempPath, bytes, { mode: 0o600 });
    const result = spawnSync("pdftotext", ["-layout", tempPath, "-"], {
      encoding: "utf8",
      maxBuffer: 2 * 1024 * 1024,
      timeout: 20_000,
    });
    if (result.error || result.status !== 0) {
      throw new Error("procurement PDF text extraction failed");
    }
    const text = String(result.stdout ?? "").replace(/\u0000/g, "").trim();
    if (!text) throw new Error("procurement PDF contains no extractable text");
    return text.length > PROCUREMENT_DOCUMENT_MAX_TEXT
      ? text.slice(0, PROCUREMENT_DOCUMENT_MAX_TEXT)
      : text;
  } finally {
    try { unlinkSync(tempPath); } catch {}
  }
}

async function acquireProcurementDocuments(activity) {
  const files = teamsFileAttachments(activity);
  if (files.length === 0) return [];
  if (files.length > PROCUREMENT_DOCUMENT_MAX_COUNT) {
    throw new Error("too many procurement documents in one Teams message");
  }
  const documents = [];
  for (let index = 0; index < files.length; index += 1) {
    const attachment = files[index];
    const content = attachment.content ?? {};
    const downloadUrl = nonBlank(content.downloadUrl);
    const parsed = new URL(downloadUrl);
    if (parsed.protocol !== "https:") {
      throw new Error("procurement document download URL is not HTTPS");
    }
    const response = await fetch(downloadUrl, { redirect: "follow" });
    if (!response.ok) {
      throw new Error(`procurement document download failed: HTTP ${response.status}`);
    }
    const bytes = await readBoundedResponse(response, PROCUREMENT_DOCUMENT_MAX_BYTES);
    const name = nonBlank(attachment.name) ?? `invoice-${index + 1}.pdf`;
    const pdf = String(content.fileType ?? "").toLowerCase() === "pdf"
      || String(name).toLowerCase().endsWith(".pdf");
    let extractedText = "";
    if (pdf) {
      try {
        extractedText = extractPdfText(bytes, index);
      } catch (error) {
        if (process.env.JASON_DOCUMENT_DUPLICATE_CHECK_REQUIRED !== "true") throw error;
      }
    }
    documents.push({
      name,
      content_type: pdf ? "application/pdf" : "application/octet-stream",
      size: bytes.length,
      sha256: createHash("sha256").update(bytes).digest("hex"),
      extracted_text: extractedText,
      source_id: nonBlank(content.uniqueId) ?? nonBlank(attachment.id) ?? "",
    });
  }
  return documents;
}

function logRuntimeFailure(result, { conversationId, messageId }) {
  if (Number(result?.httpStatus ?? 0) < 400) {
    return;
  }
  const payload = result?.payload ?? {};
  console.error(
    JSON.stringify({
      event: "jason_teams_runtime_failure",
      status: payload.status ?? "unknown",
      httpStatus: result.httpStatus,
      errorCode: payload.error_code ?? null,
      requestId: payload.request_id ?? null,
      correlationId: payload.correlation_id ?? null,
      conversationId,
      messageId,
    }),
  );
}

const auth = loadTeamsAuth();
const authConfiguration = {
  clientId: auth.clientId,
  clientSecret: auth.clientSecret,
  tenantId: auth.tenantId,
};

const adapter = new CloudAdapter(authConfiguration);
const storage = new MemoryStorage();
const agent = new AgentApplication({
  storage,
  adapter,
  agentAppId: auth.clientId,
});


async function createPersonalConversationAndSend({ aadObjectId, tenantId, text, card }) {
  const options = CreateConversationOptionsBuilder
    .create(auth.clientId, "msteams")
    .withUser(aadObjectId)
    .withTenantId(tenantId)
    .isGroup(false)
    .build();
  let messageId = null;
  let evidenceType = null;
  let syntheticMessageId = false;
  const conversation = await agent.proactive.createConversation(
    adapter,
    options,
    async (ctx) => {
      const result = await ctx.sendActivity(buildProactiveActivity(text, card));
      const evidence = resolveProactiveSendResult({ result, isCard: Boolean(card) });
      messageId = evidence?.messageId ?? null;
      evidenceType = evidence?.evidenceType ?? null;
      syntheticMessageId = Boolean(evidence?.synthetic);
    },
  );
  if (!messageId) {
    throw new Error("Teams proactive bootstrap send returned no delivery evidence");
  }
  storeCreatedConversation(conversation, aadObjectId, tenantId);
  return {
    messageId,
    evidenceType,
    syntheticMessageId,
    conversationId: conversation?.reference?.conversation?.id ?? null,
  };
}

agent.onActivity("message", async (context) => {
  const activity = context.activity;
  const text = cleanTeamsText(activity);
  const aadObjectId = activityAadObjectId(activity);
  const submitValue = activity?.value && typeof activity.value === "object" ? activity.value : null;
  const conversationId = nonBlank(activity?.conversation?.id);
  const messageId = nonBlank(activity?.id);
  // Observed from the SDK authenticated activity, never from editable
  // Adaptive Card value. Not proof of a verified original Teams card.
  const callbackReplyToId =
    typeof activity?.replyToId === "string" &&
    /^[A-Za-z0-9:._/-]{1,256}$/.test(activity.replyToId)
      ? activity.replyToId : null;
  const tenantId = activityTenantId(activity) ?? auth.tenantId;

  if (!tenantId || tenantId.toLowerCase() !== auth.tenantId.toLowerCase()) {
    await context.sendActivity(
      "Jason rejected this request because the Microsoft tenant identity could not be validated.",
    );
    return;
  }

  const hasProcurementFile = teamsFileAttachments(activity).length > 0;
  if (!text && !submitValue && !hasProcurementFile) {
    await context.sendActivity(
      "Jason currently requires text, a supported PDF attachment, or a governed card response for this conversation path.",
    );
    return;
  }
  if (!aadObjectId || !isUuid(aadObjectId)) {
    await context.sendActivity(
      "Jason could not validate your Microsoft identity for this request.",
    );
    return;
  }
  if (!conversationId || !messageId) {
    await context.sendActivity(
      "Jason could not validate the conversation context for this request.",
    );
    return;
  }

  try {
    storeConversationReference(context, aadObjectId, tenantId);
    const approvalSubmit = parseApprovalSubmit(submitValue);
    const procurementSubmit = approvalSubmit ? null : parseProcurementSubmit(submitValue);
    const billingDispositionSubmit =
      approvalSubmit || procurementSubmit
        ? null
        : parseBillingDispositionSubmit(submitValue);
    if (submitValue && !approvalSubmit && !procurementSubmit && !billingDispositionSubmit) {
      await context.sendActivity("Jason rejected this card response because its governed interaction data was invalid.");
      return;
    }
    if (approvalSubmit) {
      const claim = approvalDecisions.begin({
        tenantId,
        approvalId: approvalSubmit.approvalId,
        aadObjectId,
        decision: approvalSubmit.decision,
        messageId,
      });
      if (!claim.accepted) {
        console.log(JSON.stringify({
          event: "jason_teams_approval_duplicate_blocked",
          approvalId: approvalSubmit.approvalId,
          attemptedDecision: approvalSubmit.decision,
          existingDecision: claim.record.decision,
          existingState: claim.record.state,
          aadObjectId,
        }));
        await context.sendActivity(terminalApprovalText(claim.record));
        return;
      }
    }
    const procurementDocuments =
      approvalSubmit || procurementSubmit || billingDispositionSubmit
        ? []
        : await acquireProcurementDocuments(activity);
    const governedText = approvalSubmit
      ? `Jason approval response: ${approvalSubmit.decision} approval ${approvalSubmit.approvalId}`
      : procurementSubmit
        ? `Jason procurement submission ${procurementSubmit.submissionId}`
        : billingDispositionSubmit
          ? `Jason hardware billing disposition ${billingDispositionSubmit.caseKey}`
          : (text || (procurementDocuments.length ? "Jason procurement document intake" : ""));
    const envelope = buildConversationEnvelope({
      text: governedText,
      microsoftTenantId: auth.tenantId,
      microsoftObjectId: aadObjectId,
      conversationId,
      messageId,
      keyId: KEY_ID,
      documents: procurementDocuments.length ? procurementDocuments : undefined,
      interaction: approvalSubmit
        ? {
            kind: "approval.submit",
            approval_id: approvalSubmit.approvalId,
            decision: approvalSubmit.decision,
            selections: approvalSubmit.selections,
            channel_response_id: messageId,
            ...(callbackReplyToId ? { callback_reply_to_id: callbackReplyToId } : {}),
          }
        : procurementSubmit
          ? {
              kind: "procurement.submit",
              submission_id: procurementSubmit.submissionId,
              selections: procurementSubmit.selections,
              channel_response_id: messageId,
            }
          : billingDispositionSubmit
            ? {
                kind: "hardware.billing.disposition",
                case_key: billingDispositionSubmit.caseKey,
                disposition: billingDispositionSubmit.disposition,
                channel_response_id: messageId,
              }
            : undefined,
    });
    const signed = loadAndSignConversationEnvelope(
      envelope,
      PRIVATE_KEY_PATH,
    );
    const result = await postConversationEnvelope({
      runtimeUrl: objectiveApprovalRuntimeUrl({
        approvalId: approvalSubmit?.approvalId,
        runtimeUrl: RUNTIME_URL,
        objectiveUrl: process.env.JASON_OWNER_OBJECTIVE_URL,
      }),
      envelope: signed,
      timeoutMs: REQUEST_TIMEOUT_MS,
    });

    logRuntimeFailure(result, { conversationId, messageId });
    const recordedDecision = approvalSubmit ? canonicalDecision(result, approvalSubmit) : null;
    if (recordedDecision) {
      try {
        const updated = await updateOriginalApprovalCard({ context, store: approvalDecisions,
          tenantId, aadObjectId, conversationId, replyToId: callbackReplyToId,
          approvalSubmit, result });
        console.log(JSON.stringify({ event: "jason_teams_approval_card_state", approvalId: approvalSubmit.approvalId,
          state: updated ? "provider_updated" : "original_reference_unavailable" }));
      } catch {
        // Decision is durable. A presentation failure must never replay execution.
        console.error(JSON.stringify({ event: "jason_teams_approval_card_state", approvalId: approvalSubmit.approvalId,
          state: "update_reconciliation_required" }));
      }
    }

    if (approvalSubmit && Number(result?.httpStatus ?? 0) < 400 &&
        (recordedDecision || result?.payload?.status === "completed" ||
          (approvalSubmit.approvalId.startsWith("planapproval-") &&
           result?.payload?.status === "approved" && result?.payload?.executed === false))) {
      approvalDecisions.finalize({
        tenantId,
        approvalId: approvalSubmit.approvalId,
        resultStatus: String(result.payload.status),
      });
    } else if (approvalSubmit && ["denied", "rejected"].includes(String(result?.payload?.status ?? ""))) {
      // A definitively unauthorized/malformed interaction created no approval authority.
      // Release only this exact sender/decision claim so an unauthorized click cannot
      // permanently prevent the actual owner from deciding the still-pending request.
      approvalDecisions.release({
        tenantId,
        approvalId: approvalSubmit.approvalId,
        aadObjectId,
        decision: approvalSubmit.decision,
      });
    }
    const adaptiveReply = result?.payload?.reply?.card;
    const adaptiveReplies = Array.isArray(result?.payload?.reply?.cards)
      ? result.payload.reply.cards.filter((card) => card?.type === "AdaptiveCard")
      : [];
    if (adaptiveReplies.length > 0) {
      await context.sendActivity({
        type: "message",
        text: String(result?.payload?.reply?.text ?? "Jason procurement"),
        attachments: adaptiveReplies.map((card) => ({
          contentType: "application/vnd.microsoft.card.adaptive",
          content: card,
        })),
      });
    } else if (adaptiveReply && adaptiveReply.type === "AdaptiveCard") {
      await context.sendActivity({
        type: "message",
        text: String(result?.payload?.reply?.text ?? "Jason procurement"),
        attachments: [
          {
            contentType: "application/vnd.microsoft.card.adaptive",
            content: adaptiveReply,
          },
        ],
      });
    } else {
      await context.sendActivity(replyForRuntimeResult(result));
    }

    console.log(
      JSON.stringify({
        event: "jason_teams_turn_completed",
        status: result.payload?.status ?? "unknown",
        httpStatus: result.httpStatus,
        conversationId,
        messageId,
      }),
    );
  } catch (error) {
    console.error(
      JSON.stringify({
        event: "jason_teams_turn_failed_closed",
        error: String(error?.message ?? error),
        conversationId,
        messageId,
      }),
    );
    await context.sendActivity(SAFE_FAILURE_TEXT);
  }
});

const server = express();
server.disable("x-powered-by");
server.use(express.json({ limit: "2mb" }));
server.get("/healthz", (_req, res) => {
  res.json({
    status: "ok",
    service: "jason-teams-gateway",
    runtime: RUNTIME_URL,
  });
});
// Read-only reachability gate for signed production approvals, not an
// alternative approval or send route. Caller authentication is identical to
// /internal/proactive/send; no Teams message or approval is created.
server.post("/internal/proactive/approver-readiness", async (req, res) => {
  if (!PROACTIVE_TOKEN || req.get("authorization") !== `Bearer ${PROACTIVE_TOKEN}`) {
    res.status(401).json({ status: "rejected", error_code: "unauthorized" });
    return;
  }
  const aadObjectId = nonBlank(req.body?.aadObjectId);
  const tenantId = nonBlank(req.body?.tenantId);
  if (!isUuid(aadObjectId) || !isUuid(tenantId)) {
    res.status(400).json({ status: "rejected", error_code: "invalid_request" });
    return;
  }
  if (tenantId.toLowerCase() !== auth.tenantId.toLowerCase()) {
    res.status(403).json({ status: "rejected", error_code: "tenant_mismatch" });
    return;
  }
  try {
    const check = await assertTeamsApprovalRecipientReady({
      aadObjectId, tenantId,
      clientId: auth.clientId, clientSecret: auth.clientSecret,
    });
    console.log(JSON.stringify({ event: "jason_teams_approver_ready", aadObjectId }));
    res.json({ status: "ready", check: check.check });
  } catch (error) {
    const code = error instanceof TeamsBootstrapError
      ? error.code : "approver_readiness_unverifiable";
    const status = code === "approver_teams_license_unavailable" ? 409
      : code === "identity_not_found" ? 404
      : code === "identity_not_authorized" ? 403 : 503;
    console.error(JSON.stringify({
      event: "jason_teams_approver_unreachable", aadObjectId, errorCode: code,
    }));
    res.status(status).json({ status: "blocked", error_code: code });
  }
});

function isProductionReleaseApprovalCard(card) {
  return Array.isArray(card?.actions) && card.actions.some((action) =>
    action?.type === "Action.Submit"
    && typeof action?.data?.approval_id === "string"
    && /^relapproval-[0-9a-f]{32}$/.test(action.data.approval_id));
}

server.post("/internal/proactive/send", async (req, res) => {
  if (!PROACTIVE_TOKEN || req.get("authorization") !== `Bearer ${PROACTIVE_TOKEN}`) {
    console.error(JSON.stringify({ event: "jason_teams_proactive_rejected", errorCode: "unauthorized" }));
    res.status(401).json({ status: "rejected", error_code: "unauthorized" });
    return;
  }
  const aadObjectId = nonBlank(req.body?.aadObjectId);
  const tenantId = nonBlank(req.body?.tenantId);
  const text = nonBlank(req.body?.text);
  const card = req.body?.card && typeof req.body.card === "object" ? req.body.card : null;
  const communicationId = req.body?.communicationId;
  if ((communicationId !== undefined && !/^comm-[a-f0-9]{64}$/.test(communicationId)) || !aadObjectId || !isUuid(aadObjectId) || !tenantId || !isUuid(tenantId) || !text || text.length > 12000) {
    console.error(JSON.stringify({ event: "jason_teams_proactive_rejected", errorCode: "invalid_request", aadObjectId: aadObjectId ?? null }));
    res.status(400).json({ status: "rejected", error_code: "invalid_request" });
    return;
  }
  if (tenantId.toLowerCase() !== auth.tenantId.toLowerCase()) {
    console.error(JSON.stringify({ event: "jason_teams_proactive_rejected", errorCode: "tenant_mismatch", aadObjectId }));
    res.status(403).json({ status: "rejected", error_code: "tenant_mismatch" });
    return;
  }
  if (!isUuid(TEAMS_CATALOG_APP_ID) || ACCEPTED_TEAMS_CATALOG_APP_IDS.some((appId) => !isUuid(appId))) {
    console.error(JSON.stringify({ event: "jason_teams_proactive_rejected", errorCode: "app_not_published", aadObjectId }));
    res.status(500).json({ status: "failed", error_code: "app_not_published" });
    return;
  }
  const record = loadProactiveStore()[aadObjectId.toLowerCase()];
  if (record && record.tenantId?.toLowerCase() !== tenantId.toLowerCase()) {
    console.error(JSON.stringify({ event: "jason_teams_proactive_rejected", errorCode: "stored_tenant_mismatch", aadObjectId }));
    res.status(403).json({ status: "rejected", error_code: "stored_tenant_mismatch" });
    return;
  }
  console.log(JSON.stringify({ event: "jason_teams_proactive_preflight_passed", aadObjectId, hasStoredConversation: Boolean(record) }));
  try {
    // A Teams provider message ID is not proof that an unlicensed privileged
    // user can see a signed card. Check license before app bootstrap or send.
    if (isProductionReleaseApprovalCard(card)) {
      await assertTeamsApprovalRecipientReady({
        aadObjectId, tenantId,
        clientId: auth.clientId, clientSecret: auth.clientSecret,
      });
    }
    const bootstrap = await ensureTeamsUserBootstrap({
      aadObjectId,
      tenantId,
      clientId: auth.clientId,
      clientSecret: auth.clientSecret,
      catalogAppId: TEAMS_CATALOG_APP_ID,
      acceptedCatalogAppIds: ACCEPTED_TEAMS_CATALOG_APP_IDS,
    });
    if (communicationId !== undefined) {
      const payloadDigest = createHash("sha256").update(JSON.stringify({ aadObjectId, tenantId, text, card })).digest("hex");
      const claim = approvalDecisions.beginSend({ tenantId, aadObjectId, communicationId, payloadDigest });
      if (!claim.accepted) {
        if (claim.record.state === "provider_accepted") res.json(claim.record.result);
        else res.status(409).json({ status:"blocked", error_code:"communication_reconciliation_required" });
        return;
      }
    }
    let messageId;
    let evidenceType = null;
    let syntheticMessageId = false;
    let conversationId = record?.reference?.conversation?.id ?? null;
    let bootstrapCreated = false;
    if (record) {
      await adapter.continueConversation(record.identity, record.reference, async (ctx) => {
        const result = await ctx.sendActivity(buildProactiveActivity(text, card));
        const evidence = resolveProactiveSendResult({ result, isCard: Boolean(card) });
        messageId = evidence?.messageId ?? null;
        evidenceType = evidence?.evidenceType ?? null;
        syntheticMessageId = Boolean(evidence?.synthetic);
      });
    } else {
      const created = await createPersonalConversationAndSend({ aadObjectId, tenantId, text, card });
      messageId = created.messageId;
      evidenceType = created.evidenceType;
      syntheticMessageId = created.syntheticMessageId;
      conversationId = created.conversationId;
      bootstrapCreated = true;
    }
    if (!messageId) throw new Error("Teams proactive send returned no delivery evidence");
    if (!syntheticMessageId) recordIssuedApprovalCard({ store: approvalDecisions, card,
      tenantId, aadObjectId, conversationId, messageId });
    console.log(JSON.stringify({ event: "jason_teams_proactive_sent", aadObjectId, conversationId, messageId, evidenceType, syntheticMessageId, bootstrapCreated }));
    const sendResult = {
      status: "succeeded",
      channel: "microsoft_teams",
      message_id: messageId,
      delivery_evidence_type: evidenceType,
      message_id_synthetic: syntheticMessageId,
      conversation_id: conversationId,
      bootstrap_created: bootstrapCreated,
      app_installation: bootstrap.appInstallation,
    };
    if (communicationId !== undefined) approvalDecisions.completeSend({
      tenantId, aadObjectId, communicationId, result:sendResult });
    res.json(sendResult);
  } catch (error) {
    const bootstrapCode = error instanceof TeamsBootstrapError ? error.code : null;
    console.error(JSON.stringify({
      event: "jason_teams_proactive_failed",
      aadObjectId,
      errorCode: bootstrapCode ?? "teams_send_failed",
      error: String(error?.message ?? error),
    }));
    const status = bootstrapCode === "identity_not_found" ? 404
      : bootstrapCode === "identity_not_authorized" ? 403
      : bootstrapCode === "approver_teams_license_unavailable" ? 409
      : bootstrapCode === "approver_readiness_unverifiable" ? 503
      : bootstrapCode === "conversation_pending" ? 503
      : 502;
    res.status(status).json({ status: "failed", error_code: bootstrapCode ?? "teams_send_failed" });
  }
});

// Existing bot updates only its stored original cards after canonical consent.
server.post("/internal/proactive/update-approval", async (req, res) => {
  if (!PROACTIVE_TOKEN || req.get("authorization") !== `Bearer ${PROACTIVE_TOKEN}`) {
    res.status(401).json({status:"rejected",error_code:"unauthorized"});return;
  }
  const {tenantId,aadObjectId,approvalId,decisionStatus,card}=req.body ?? {};
  if (!isUuid(tenantId) || !isUuid(aadObjectId) || tenantId.toLowerCase() !== auth.tenantId.toLowerCase()
      || !/^[A-Za-z0-9-]{1,128}$/.test(approvalId ?? "") || !["approved","denied","replaced"].includes(decisionStatus)) {
    res.status(403).json({status:"rejected",error_code:"approval_update_scope_invalid"});return;
  }
  try {
    const messageIds=await updateIssuedApprovalCards({adapter,store:approvalDecisions,
      proactiveRecord:loadProactiveStore()[aadObjectId.toLowerCase()],
      tenantId,aadObjectId,approvalId,status:decisionStatus,card});
    res.json({status:"succeeded",message_ids:messageIds,approval_id:approvalId});
  } catch {
    res.status(503).json({status:"blocked",error_code:"approval_update_reconciliation_required"});
  }
});

// Internal receipt reconciliation only; never casts a decision or resends.
server.post("/internal/proactive/receipt", (req, res) => {
  if (!PROACTIVE_TOKEN || req.get("authorization") !== `Bearer ${PROACTIVE_TOKEN}`) {
    res.status(401).json({status:"rejected",error_code:"unauthorized"});return;
  }
  const {tenantId,aadObjectId,communicationId}=req.body ?? {};
  if (!isUuid(tenantId) || !isUuid(aadObjectId) || tenantId.toLowerCase() !== auth.tenantId.toLowerCase()
      || !/^comm-[a-f0-9]{64}$/.test(communicationId ?? "")) {
    res.status(403).json({status:"rejected",error_code:"receipt_scope_invalid"});return;
  }
  try {
    const record=approvalDecisions.sendReceipt({tenantId,aadObjectId,communicationId});
    res.json({status:record?.state ?? "not_attempted",result:record?.result ?? null});
  } catch {
    res.status(503).json({status:"blocked",error_code:"receipt_unavailable"});
  }
});

server.post(
  "/api/messages",
  createAgentRequestHandler(agent, authConfiguration),
);

server.listen(PORT, "0.0.0.0", () => {
  console.log(
    JSON.stringify({
      event: "jason_teams_gateway_started",
      port: PORT,
      tenantId: auth.tenantId,
      clientId: auth.clientId,
    }),
  );
});
