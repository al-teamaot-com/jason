# Standalone MSA matching UI facade; NOT another vendor integration.
# Exact reviewed immutable runtime base image required for any release.
ARG JASON_RUNTIME_BASE_IMAGE
FROM ${JASON_RUNTIME_BASE_IMAGE}
USER root
WORKDIR /app
COPY implementation/connectors /app/implementation/connectors
COPY implementation/kernel /app/implementation/kernel
COPY implementation/orchestrator /app/implementation/orchestrator
COPY implementation/runtime_service/src/jason_runtime/itglue_msa_*.py /app/implementation/runtime_service/src/jason_runtime/
COPY infrastructure/itglue-msa-mapping/server.py /app/infrastructure/itglue-msa-mapping/server.py
COPY infrastructure/itglue-msa-mapping/policy.json /app/infrastructure/itglue-msa-mapping/policy.json
RUN mkdir -p /var/lib/jason/msa-audit && chown 1000:1000 /var/lib/jason/msa-audit && chmod 0700 /var/lib/jason/msa-audit && chmod -R go-w /app && chmod -R a+rX /app
USER 1000:1000
CMD ["python","/app/infrastructure/itglue-msa-mapping/server.py"]
