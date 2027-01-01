"""Disconnected kernel verification of the bounded DOCKER-USER amendment."""
import os
import re
import select
import shlex
import subprocess
import sys

from tools import partner_preprod_provisioning as deploy


def render_rules(obs, pins, resolvers):
    # Independent tuple oracle; production-generated scope tags are compared
    # separately, never used to construct this oracle.
    peer = deploy.PEER
    tuples = [(obs["overlay"], deploy.HOST_LINK, obs["relay"], peer, "tcp", 18000)]
    tuples += [(deploy.HOST_LINK, obs["uplink"], peer, x, "tcp", 443)
               for x in sorted(set().union(*pins.values()))]
    tuples += [(deploy.HOST_LINK, obs["uplink"], peer, x, p, 53)
               for x in sorted(resolvers) for p in ("tcp", "udp")]
    rows = []
    for n, (i, o, s, d, p, port) in enumerate(tuples):
        for suffix, ingress, egress, src, dst, port_key, state, direction in (
            ("orig", i, o, s, d, "--dport", "NEW,ESTABLISHED", "ORIGINAL"),
            ("reply", o, i, d, s, "--sport", "ESTABLISHED", "REPLY")):
            rows.append(("-i", ingress, "-o", egress, "-s", src+"/32", "-d", dst+"/32",
                "-p", p, "-m", p, port_key, str(port), "-m", "conntrack", "--ctstate", state,
                "--ctdir", direction, "-m", "comment", "--comment",
                f"jason-graph-{'a'*16}-{n:02d}-{suffix}", "-j", "ACCEPT"))
    return rows


def exercise_forwarding(run, review, observations):
    assert os.geteuid() == 0 and os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    assert os.environ.get("JASON_DISPOSABLE_GRAPH_TEST") == "github-hosted"
    obs = observations()
    pins = {"login.microsoftonline.com":["1.0.0.1","1.1.1.1"],
            "graph.microsoft.com":["8.8.4.4","8.8.8.8"]}
    resolvers = ["4.2.2.2","9.9.9.9","149.112.112.112"]
    targets = sorted(set().union(*pins.values()))
    badtarget = "208.67.222.222"
    fake_bao, bao_bridge = "172.22.0.2", "br-000000000000"
    plan = review(microsoft=pins, resolvers=resolvers, openbao_transport=deploy.pilot.BAO_RELAY_PROFILE)
    assert all(fake_bao+"/32" not in row for row in plan["routes"])
    assert "8200" not in plan["host_nft"] and "8200" not in plan["namespace_nft"]
    assert fake_bao not in plan["host_nft"] and fake_bao not in plan["namespace_nft"]
    h,p,r,b,w,x = ("jgfw-host","jgfw-pilot","jgfw-relay","jgfw-vault","jgfw-wan","jgfw-out")
    ip, created = deploy.IP, []
    def net(name,*args): return run([ip,"-n",name,*args])
    def ns(name,*args,raw=None): return run([ip,"netns","exec",name,*args],raw)
    def rule(*args): return ns(h,"/usr/sbin/iptables","-w","5",*args)
    def snapshot():
        return tuple(re.sub(r"\[\d+:\d+\]","[0:0]",s) for s in
            ns(h,"/usr/sbin/iptables-save").decode().splitlines() if not s.startswith("#"))
    def raw_hits():
        rows=[a for a in ns(h,"/usr/sbin/iptables-save","-c","-t","raw").decode().splitlines()
              if "-A PREROUTING " in a and fake_bao+"/32" in a and "-j DROP" in a]
        assert len(rows)==1
        return int(re.match(r"\[(\d+):\d+\]",rows[0]).group(1))
    def wire(other,dev,far,local,remote,size):
        net(h,"link","add",dev,"type","veth","peer","name",far,"netns",other)
        for n,l,a in ((h,dev,local),(other,far,remote)):
            net(n,"address","add",a+size,"dev",l);net(n,"link","set",l,"up")
    def probe(server,client,dest,port,allowed,source="0.0.0.0",udp=False):
        # A real listening denial target, never an unused port.
        kind="SOCK_DGRAM" if udp else "SOCK_STREAM"
        setup=f"import socket,errno; s=socket.socket(socket.AF_INET,socket.{kind});s.setsockopt(socket.SOL_SOCKET,socket.SO_REUSEADDR,1);"
        listen=setup+f"s.settimeout(3);s.bind(('{dest}',{port}));"+("" if udp else "s.listen();")+(
            "print('ready',flush=True);"+("data,a=s.recvfrom(4);s.sendto(data,a)" if udp
            else "q,a=s.accept();q.sendall(b'yes');q.close()"))
        with subprocess.Popen([ip,"netns","exec",server,sys.executable,"-I","-B","-c",listen],
                              cwd="/",env=deploy.pilot.ENGINE_ENV,stdout=subprocess.PIPE) as child:
            try:
                assert select.select([child.stdout],[],[],5)[0] and child.stdout.readline().strip()==b"ready"
                test=setup+f"s.bind(('{source}',0));s.settimeout(.7)\ntry:\n s.connect(('{dest}',{port}))\nexcept TimeoutError: print('denied')\nexcept PermissionError as e:\n assert e.errno in (errno.EPERM,errno.EACCES)\n print('denied')\nelse:\n"
                if udp:
                    test+=" try:\n  s.send(b'yes')\n  data=s.recv(4)\n except TimeoutError: print('denied')\n except PermissionError as e:\n  assert e.errno in (errno.EPERM,errno.EACCES)\n  print('denied')\n else:\n  assert data==b'yes'\n  print('ok')"
                else:
                    test+=" assert s.recv(4)==b'yes'\n print('ok')"
                assert ns(client,sys.executable,"-I","-B","-c",test).strip()==(b"ok" if allowed else b"denied")
                if allowed:assert child.wait(timeout=4)==0
            finally:
                if child.poll() is None: child.kill()
    try:
        existing=run([ip,"netns","list"]).decode().splitlines()
        assert not {a.split()[0] for a in existing if a.split()} & {h,p,r,b,w,x}
        for n in (h,p,r,b,w,x):
            run([ip,"netns","add",n]);created.append(n);net(n,"link","set","lo","up")
        wire(p,deploy.HOST_LINK,deploy.PEER_LINK,deploy.HOST,deploy.PEER,"/30")
        wire(r,obs["overlay"],obs["relay_dev"],obs["gateway"],obs["relay"],"/24")
        wire(b,bao_bridge,"bao0","172.22.0.1",fake_bao,"/24")
        wire(w,obs["uplink"],"wan0","192.0.2.1","192.0.2.2","/30")
        wire(x,"jg-wrong","outside0","198.18.0.1","198.18.0.2","/30")
        net(r,"address","add","10.11.12.12/32","dev",obs["relay_dev"])
        for dst in targets+resolvers+[badtarget]:
            net(w,"address","add",dst+"/32","dev","lo");net(h,"route","add",dst+"/32","via","192.0.2.2")
        net(b,"route","add",obs["relay"]+"/32","via","172.22.0.1")
        net(r,"route","add",fake_bao+"/32","via",obs["gateway"])
        net(r,"route","add","192.0.2.2/32","via",obs["gateway"])
        net(w,"route","add",obs["relay"]+"/32","via","192.0.2.1")
        net(x,"route","add",deploy.PEER+"/32","via","198.18.0.1")
        ns(h,"/usr/sbin/sysctl","-w","net.ipv4.ip_forward=1")
        ns(p,"/usr/sbin/nft","-f","-",raw=deploy.PROBE_RULES)
        ns(h,"/usr/sbin/nft","-f","-",raw=plan["host_nft"].encode())
        ns(p,"/usr/sbin/nft","-f","-",raw=plan["namespace_nft"].encode())
        for op in plan["routes"]:net(p,*op[3:])
        net(p,"route","add",badtarget+"/32","via",deploy.HOST,"dev",deploy.PEER_LINK)
        net(r,*plan["relay_route"][1:])
        for n in created:
            assert not net(n,"-4","route","show","default").strip() and not net(n,"-6","route","show","default").strip()
        rule("-P","FORWARD","DROP");rule("-N","DOCKER-USER");rule("-N","DOCKER-FORWARD")
        rule("-A","FORWARD","-j","DOCKER-USER");rule("-A","FORWARD","-j","DOCKER-FORWARD")
        rule("-A","DOCKER-FORWARD","-i",obs["overlay"],"-o",obs["uplink"],"-s",obs["relay"]+"/32","-d","192.0.2.2/32","-p","tcp","--dport","9998","-j","ACCEPT")
        rule("-A","DOCKER-FORWARD","-i",obs["uplink"],"-o",obs["overlay"],"-s","192.0.2.2/32","-d",obs["relay"]+"/32","-p","tcp","--sport","9998","-j","ACCEPT")
        rule("-A","DOCKER-FORWARD","-i",obs["overlay"],"-o",obs["uplink"],"-p","tcp","--dport","9999","-j","DROP")
        rule("-t","raw","-A","PREROUTING","-d",fake_bao+"/32","!","-i",bao_bridge,"-j","DROP")
        rule("-t","raw","-A","PREROUTING","-d","127.0.0.1/32","!","-i","lo","-p","tcp","--dport","8200","-j","DROP")
        base=snapshot()
        nftbase={n:ns(n,"/usr/sbin/nft","list","table","inet","jason_graph_connected") for n in (h,p)}
        assert ":FORWARD DROP [0:0]" in base and not any(a.startswith("-A DOCKER-USER ") for a in base)
        assert [a for a in base if a.startswith("-A FORWARD ")]==["-A FORWARD -j DOCKER-USER","-A FORWARD -j DOCKER-FORWARD"]
        def full_readback():
            return {"filter":ns(h,"/usr/sbin/iptables-save","-t","filter"),
                "raw":ns(h,"/usr/sbin/iptables-save","-t","raw"),
                "docker_user":rule("-S","DOCKER-USER"),
                "host_nft":ns(h,"/usr/sbin/nft","-j","list","ruleset"),
                "pilot_nft":ns(p,"/usr/sbin/nft","-j","list","ruleset")}
        before=full_readback();stable_before=deploy.forwarding_baseline(before)
        amendment=review(microsoft=pins,resolvers=resolvers,openbao_transport=deploy.pilot.BAO_RELAY_PROFILE,
            forwarding_review={"before":before,"reviewed_sha256":{k:deploy.install.hash_bytes(v) for k,v in stable_before.items()},
                "transaction_nonce":"a"*16})["forwarding_amendment"]
        rules=[tuple(row) for row in amendment["rules"]]
        assert rules==render_rules(obs,pins,resolvers) and len(rules)==22 and not any("8200" in a for a in rules)
        def preserve(n):
            now=snapshot();owned=[a for a in now if a.startswith("-A DOCKER-USER ")]
            assert tuple(a for a in now if a not in owned)==base and len(owned)==n
            assert [shlex.split(a)[shlex.split(a).index("--comment")+1] for a in owned]==[
                a[a.index("--comment")+1] for a in rules[:n]]
            for a in rules[:n]:rule("-C","DOCKER-USER",*a)
            assert all(ns(name,"/usr/sbin/nft","list","table","inet","jason_graph_connected")==original for name,original in nftbase.items())
        def paths(ok):
            probe(p,r,deploy.PEER,18000,ok,obs["relay"])
            for dst in targets:probe(w,p,dst,443,ok,deploy.PEER)
            for dst in resolvers:
                probe(w,p,dst,53,ok,deploy.PEER);probe(w,p,dst,53,ok,deploy.PEER,True)
        def negative():
            probe(p,r,deploy.PEER,18000,False,"10.11.12.12");probe(p,x,deploy.PEER,18000,False,"198.18.0.2")
            probe(p,r,deploy.PEER,18001,False,obs["relay"]);probe(w,p,targets[0],80,False,deploy.PEER)
            probe(w,p,targets[0],443,False,deploy.PEER,True);probe(w,p,badtarget,443,False,deploy.PEER)
            before=raw_hits();probe(b,r,fake_bao,8200,False,obs["relay"]);assert raw_hits()>before
            probe(w,r,"192.0.2.2",9999,False,obs["relay"]);probe(w,r,"192.0.2.2",9998,True,obs["relay"])
        paths(False);negative();preserve(0)
        for n,a in enumerate(rules,1):rule("-A","DOCKER-USER",*a);preserve(n)
        paths(True);negative();preserve(22)
        for n,a in enumerate(reversed(rules),1):
            rule("-C","DOCKER-USER",*a);rule("-D","DOCKER-USER",*a);preserve(len(rules)-n)
        paths(False);negative();preserve(0);assert snapshot()==base
        assert deploy.forwarding_baseline(full_readback())==stable_before
    finally:
        for n in reversed(created):run([ip,"netns","delete",n])
