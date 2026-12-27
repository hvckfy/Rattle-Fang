"""Hosted-only A1 disposable PostgreSQL identity, observation and controls.

No operator database, service credentials, user-selected host/command, raw
SQL outputs or database logs. This fixture requires exact released PG17.6
container, exact source-published executable and independent prior proof
receipts. All credentials/data are generated solely for this CI attempt.
"""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import secrets
import shutil
import stat
import subprocess
import tempfile
import time

PACKAGE=Path(__file__).resolve().parents[1]
IMAGE="postgres:17.6-bookworm@sha256:f3bd19c606e442c3d7bdfa8002e03fe260a1023351e0ea4598032022b68dd6e3"
DIGEST=IMAGE.split("@")[1]
NAME="fang-session-store-a1-pg"
ADMIN="fang_store_admin"
OWNER="fang_store_owner"
SERVICE="fang_store_service"
OUTSIDE="fang_store_outside"
DB="fang_store_ci"
NS="fang_session_store_a1"
KEY=5062413524388757809
MAX_LOG=16*1024*1024
CATALOG_SOURCE_SHA="bbbc51900616436df4b0fb3e4ee3ba9c95f84fe955ada93340357542c2b87a26"
CATALOG_SQL_SHA="7faf4f49584490479ec5b3a2748dd3c01def388fe887e46945d12a5d5ef843fc"
CATALOG_SQL_BYTES=16958
ACTIVITY_QUERY_SIZE=32768
LOCAL_APP="fang-a1-ci-sql"
RETIRE_SQL=("SELECT pg_catalog.pg_backend_pid(), count(*) FROM pg_catalog.pg_stat_activity "
            "WHERE datname='fang_store_ci' AND usename IN ('fang_store_owner','fang_store_service');")
# PG17.6 backend_startup.c:203-215, common/ip.c:236-245,
# auth.c:654-668, postinit.c:253-299, postgres.c:5216-5221.
# Only complete Docker timestamped, UTC, LOG records for the exact local
# administrator observer are allowed in pre-admission refusal evidence.
LOCAL_LOG=re.compile(rb"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?Z "
    rb"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3} UTC "
    rb"\[([1-9][0-9]{0,9})\] user=([^ ]*) db=([^ ]*) app=([^ ]*) LOG:  (.*)$")
LOCAL_DISCONNECT=re.compile(rb"disconnection: session time: [0-9]+:[0-9]{2}:[0-9]{2}\.[0-9]{3} user=fang_store_admin database=fang_store_ci host=\[local\]")
MAPPING={"5432/tcp":[{"HostIp":"127.0.0.1","HostPort":"15434"}]}
MODES=("isolated","system")
CATALOG_CASES=(
    "service-createrole",
    "owner-inherit",
    "service-member",
    "service-member-reverse",
    "owner-member",
    "owner-member-reverse",
    "role-setting",
    "default-acl",
    "public-connect",
    "outsider-connect",
    "service-temp",
    "service-db-create",
    "public-schema",
    "outside-schema",
    "service-schema-create",
    "public-table",
    "outside-table",
    "outside-column",
    "service-extra-select",
    "service-grant-option",
    "service-insert",
    "service-update",
    "service-delete",
    "db-owner",
    "extra-relation",
    "extra-function",
    "extra-type",
    "extra-operator",
    "column-nullable",
    "column-default",
    "column-name",
    "check-expression",
    "missing-check",
    "extra-index",
    "index-order",
    "partial-index",
    "foreign-key-action",
    "trigger-disable",
    "rls",
    "rewrite",
)
SCHEMA_SHA="ce8a2df5d139a8b17b91606c9d338a972f2e255162dec0a2975c4c7e5e7fb045"
CONFIG="""listen_addresses = '*'
port = 5432
unix_socket_directories = '/var/run/postgresql'
password_encryption = 'scram-sha-256'
ssl = on
ssl_cert_file = '/ci-certs/server.crt'
ssl_key_file = '/ci-certs/server.key'
hba_file = '/ci-conf/pg_hba.conf'
log_connections = on
log_disconnections = on
log_hostname = off
log_timezone = 'UTC'
lc_messages = 'C'
track_activities = on
track_activity_query_size = 32768
log_statement = 'all'
log_parameter_max_length = 0
log_parameter_max_length_on_error = 0
log_min_error_statement = panic
log_line_prefix = '%m [%p] user=%u db=%d app=%a '
"""
HBA="""local all fang_store_admin,fang_store_owner trust
local all all reject
hostssl fang_store_ci fang_store_owner,fang_store_service 0.0.0.0/0 scram-sha-256
hostssl fang_store_ci fang_store_owner,fang_store_service ::/0 scram-sha-256
host all all 0.0.0.0/0 reject
host all all ::/0 reject
"""

def require(ok,reason):
    if not ok:
        raise AssertionError(reason)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def unique_object(rows):
    result={}
    for k,v in rows:
        require(k not in result,"duplicate JSON key")
        result[k]=v
    return result

def run(argv,data=None,timeout=30,limit=1024*1024):
    # All argv are fixed CI commands plus validated paths/IDs. Bound each
    # diagnostic file in the child, never pass credentials in argv and never
    # expose SQL/driver output on failure.
    def cap():
        resource.setrlimit(resource.RLIMIT_FSIZE,(limit+1,limit+1))
    try:
        with tempfile.TemporaryFile() as out,tempfile.TemporaryFile() as err:
            supplied={"input":data} if data is not None else {"stdin":subprocess.DEVNULL}
            result=subprocess.run(argv,stdout=out,stderr=err,timeout=timeout,
                                  check=False,preexec_fn=cap,**supplied)
            require(out.tell()<=limit and err.tell()<=limit,"oversized private fixture diagnostic")
            out.seek(0)
            err.seek(0)
            return result.returncode,out.read(),err.read()
    except (OSError,subprocess.TimeoutExpired):
        raise AssertionError("bounded disposable fixture command failed") from None

def exact(argv,data=None,timeout=30,limit=1024*1024):
    code,out,err=run(argv,data,timeout,limit)
    require(code==0,"fixed disposable fixture command refused")
    return out,err

def sha_file(path,maximum):
    fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        first=os.fstat(f.fileno())
        require(stat.S_ISREG(first.st_mode) and 0<first.st_size<=maximum,"wrong bounded fixture input")
        data=f.read(maximum+1)
        after=os.fstat(f.fileno())
        require(len(data)==first.st_size==after.st_size and first.st_ino==after.st_ino,
                "fixture input changed while read")
    return sha(data)

def write_private(path,data,mode=0o600):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,mode)
    with os.fdopen(fd,"wb") as stream:
        stream.write(data)
    os.chmod(path,mode,follow_symlinks=False)

def replace_file(path,data):
    # Same private owned directory. Atomic replacement, no arbitrary path,
    # no following a symlink. Directory, not individual file, is bound.
    require(path.is_file() and not path.is_symlink(),"wrong fixed configuration leaf")
    temp=path.with_name(path.name+".next")
    write_private(temp,data,0o644)
    os.replace(temp,path)

def ci_context():
    require(os.environ.get("FANG_SESSION_STORE_A1_CI")=="yes","disposable fixture not authorized")
    require(os.environ.get("GITHUB_ACTIONS")=="true" and os.environ.get("RUNNER_OS")=="Linux",
            "hosted Linux CI identity missing")
    run_id,attempt=os.environ.get("GITHUB_RUN_ID",""),os.environ.get("GITHUB_RUN_ATTEMPT","")
    require(re.fullmatch(r"[1-9][0-9]{0,20}",run_id) and re.fullmatch(r"[1-9][0-9]{0,6}",attempt),
            "wrong exact hosted run identity")
    parent=Path(os.environ.get("RUNNER_TEMP","/nonexistent"))
    require(parent.is_absolute() and parent.is_dir() and not parent.is_symlink()
            and "," not in str(parent),"wrong runner private root")
    return parent/"fang-session-store-a1",run_id+":"+attempt

def one_json(argv):
    out,err=exact(argv)
    require(not err,"unexpected Docker inspect diagnostic")
    rows=json.loads(out,object_pairs_hook=unique_object)
    require(isinstance(rows,list) and len(rows)==1 and isinstance(rows[0],dict),
            "wrong exact Docker inspect roster")
    return rows[0]

class Fixture:
    def __init__(self,mode,receipt):
        require(mode in MODES,"unknown provider")
        self.mode=mode
        self.root,self.run=ci_context()
        self.receipt=receipt
        self.cid=None
        self.created=False
        self.image_id=None
        self.baseline=None
        self.events=[]
        self.exe=PACKAGE/"bazel-bin/session_authority_fixture"
        self.owner=self.root/"owner.password"
        self.service=self.root/"service.password"
        self.ca=self.root/"ca.pem"
        self.config=self.root/"config/postgresql.conf"
        self.hba=self.root/"config/pg_hba.conf"
        self.exe_digest=sha_file(self.exe.resolve(strict=True),64*1024*1024)
        require(os.access(self.exe,os.X_OK) and self.exe_digest==receipt["consumer_sha256"],
                "unbound published A1 consumer")
        require(sha_file(PACKAGE/"fixtures/schema.sql",65536)==SCHEMA_SHA,
                "wrong exact disposable schema")

    def verify_image(self):
        image=one_json(["docker","image","inspect",IMAGE])
        require(re.fullmatch(r"sha256:[0-9a-f]{64}",image["Id"]),"wrong fixed image ID")
        allowed={"postgres@"+DIGEST,"docker.io/library/postgres@"+DIGEST,"library/postgres@"+DIGEST}
        require(any(x in allowed for x in image["RepoDigests"]),"wrong exact image digest")
        if self.image_id is None:
            self.image_id=image["Id"]
        require(image["Id"]==self.image_id,"fixed image identity changed")
        return image

    def inspect(self):
        require(re.fullmatch(r"[0-9a-f]{64}",self.cid or ""),"wrong private container ID")
        path=self.root/"pg.cid"
        require(sha_file(path,65)==sha((self.cid+"\n").encode())
                or sha_file(path,65)==sha(self.cid.encode()),"changed container ID file")
        self.verify_image()
        c=one_json(["docker","inspect",self.cid])
        require(c["Id"]==self.cid and c["Name"]=="/"+NAME and c["Config"]["Image"]==IMAGE
                and c["Image"]==self.image_id and c["State"]["Running"] is True,
                "wrong exact disposable running container")
        labels=c["Config"]["Labels"]
        require(labels.get("org.fang.session-store-a1")=="true"
                and labels.get("org.fang.session-store-a1.run")==self.run,
                "wrong exact container owner/run")
        host=c["HostConfig"]
        require(host["PortBindings"]==MAPPING and c["NetworkSettings"]["Ports"]==MAPPING
                and host["Privileged"] is False and host["NetworkMode"] not in ("host","none")
                and not host.get("PublishAllPorts",False),"wrong exact loopback mapping")
        binds={m["Destination"]:(m["Source"],m["RW"]) for m in c["Mounts"] if m["Type"]=="bind"}
        require(binds=={"/ci-certs":(str(self.root/"certs"),False),
                        "/ci-conf":(str(self.root/"config"),False),
                        "/ci-admin.password":(str(self.root/"admin.password"),False)},
                "wrong exact container bind roster")
        require(all(m["Type"] in ("bind","volume") and
                    (m["Type"]!="volume" or m["Destination"]=="/var/lib/postgresql/data")
                    for m in c["Mounts"]),"unexpected container mount")
        return c

    def psql(self,sql,role=ADMIN,database=DB,timeout=30):
        require(role in (ADMIN,OWNER) and database in (DB,"postgres"),"wrong fixed local SQL role")
        argv=["docker","exec","-i","-e","PGOPTIONS=-c client_min_messages=warning","-e","PGAPPNAME="+LOCAL_APP,self.cid,
              "psql","-X","-qAt","-h","/var/run/postgresql","-v","ON_ERROR_STOP=1",
              "-U",role,"-d",database]
        out,err=exact(argv,sql.encode(),timeout)
        require(err==b"","fixed disposable local SQL diagnostic")
        return out.strip()

    def wait_retired(self):
        # Independent local administrator only. Polls fixture-created psql
        # and candidate backend exit, not the actual runtime's stricter
        # owner/service census, and never retries a candidate call.
        deadline=time.monotonic()+5
        observed=[]
        for _ in range(250):
            seen=self.psql(RETIRE_SQL,timeout=3)
            row=re.fullmatch(rb"([1-9][0-9]{0,9})\|([0-9]{1,6})",seen)
            require(row is not None and row[1] not in observed,"wrong bounded backend observer identity")
            observed.append(row[1])
            if row[2]==b"0":
                return tuple(observed)
            if time.monotonic()>=deadline:
                break
            time.sleep(.02)
        raise AssertionError("owner/service fixture or candidate backend did not retire")

    def census(self):
        self.wait_retired()
        # Independently check ALL synthetic values including the inert
        # session digest without outputting that row, key or digest.
        actual=self.psql("""SELECT
 (SELECT count(*)::text FROM fang_session_store_a1.store_meta),
 (SELECT count(*)::text FROM fang_session_store_a1.account_scope),
 (SELECT count(*)::text FROM fang_session_store_a1.session_digest),
 (SELECT count(*) FROM fang_session_store_a1.store_meta WHERE singleton=1 AND schema_version=1 AND installation_id=71 AND total_retained=1),
 (SELECT count(*) FROM fang_session_store_a1.account_scope WHERE tenant_id=1 AND account_id=1 AND credential_epoch=0 AND verifier_revision=0 AND clock_floor_seconds=1 AND retained_count=1),
 (SELECT count(*) FROM fang_session_store_a1.session_digest WHERE session_profile=2 AND key_id=1 AND token_digest=pg_catalog.decode(pg_catalog.repeat('11',32),'hex') AND tenant_id=1 AND account_id=1 AND issued_at_seconds=1 AND expires_at_seconds=2 AND issued_limit_seconds=1 AND credential_epoch=0 AND NOT revoked),
 (SELECT count(*) FROM pg_catalog.pg_stat_activity WHERE datname='fang_store_ci' AND usename IN ('fang_store_owner','fang_store_service')),
 (SELECT count(*) FROM pg_catalog.pg_locks l JOIN pg_catalog.pg_stat_activity a ON a.pid=l.pid WHERE a.datname='fang_store_ci' AND a.usename IN ('fang_store_owner','fang_store_service') AND l.locktype='advisory');""")
        require(actual==b"1|1|1|1|1|1|0|0","disposable ledger-free exact data or retirement changed")
        return sha(actual)

    def verify_settings(self,ssl_on=True,trust=False):
        require(self.psql("SHOW server_version_num; SHOW ssl; SHOW password_encryption; "
                          "SHOW log_parameter_max_length; SHOW log_parameter_max_length_on_error; "
                          "SELECT pg_catalog.pg_is_in_recovery();",database="postgres")
                ==b"170006\n"+(b"on" if ssl_on else b"off")+b"\nscram-sha-256\n0\n0\nf",
                "wrong actual PG17.6/TLS/diagnostic configuration")
        require(self.psql("SELECT setting FROM pg_catalog.pg_settings WHERE name='track_activity_query_size'; "
                          "SHOW track_activities; SHOW log_timezone; SHOW log_hostname; SHOW lc_messages;",
                          database="postgres")==b"32768\non\nUTC\noff\nC",
                "wrong complete actual activity-query/log identity configuration")
        want_type="hostssl" if ssl_on else "hostnossl"
        want_method="trust" if trust else "scram-sha-256"
        actual=self.psql("SELECT type||'|'||array_to_string(database,',')||'|'||array_to_string(user_name,',')||'|'||auth_method "
                         "FROM pg_catalog.pg_hba_file_rules WHERE error IS NULL ORDER BY line_number;",database="postgres")
        expected=("\n".join(("local|all|fang_store_admin,fang_store_owner|trust","local|all|all|reject",
            want_type+"|fang_store_ci|fang_store_owner,fang_store_service|"+want_method,
            want_type+"|fang_store_ci|fang_store_owner,fang_store_service|"+want_method,
            "host|all|all|reject","host|all|all|reject"))).encode()
        require(actual==expected and self.psql("SELECT count(*) FROM pg_catalog.pg_hba_file_rules WHERE error IS NOT NULL;",
                                             database="postgres")==b"0","wrong actual exact local/host authentication rules")

    def start(self):
        require(not self.root.exists() and not self.root.is_symlink(),"private fixture root already exists")
        self.root.mkdir(mode=0o700)
        self.created=True
        for directory in ("config","certs"):
            (self.root/directory).mkdir(mode=0o755)
            os.chmod(self.root/directory,0o755)
        # Collision is refused; never remove a pre-existing named container.
        code,out,err=run(["docker","container","ls","-a","--filter","name=^/"+NAME+"$","--format","{{.ID}}"])
        require(code==0 and out==b"" and err==b"","fixed disposable container already exists")
        exact(["docker","pull",IMAGE],timeout=300)
        self.verify_image()
        passwords=tuple(secrets.token_hex(32) for _ in range(3))
        require(len(set(passwords))==3,"synthetic credentials collided")
        for path,value in zip((self.root/"admin.password",self.owner,self.service),passwords):
            write_private(path,value.encode())
        write_private(self.config,CONFIG.encode(),0o644)
        write_private(self.hba,HBA.encode(),0o644)
        # Stable private CA and distinct wrong CA; all cert generation is
        # hosted; only server leaf and key are mounted, not CA private key.
        for prefix,subject in (("ca","Fang disposable A1 CI CA"),("wrong-ca","Fang wrong A1 CI CA")):
            exact(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-sha256","-days","2",
                   "-subj","/CN="+subject,"-addext","basicConstraints=critical,CA:TRUE",
                   "-keyout",str(self.root/(prefix+".key")),"-out",str(self.root/(prefix+".pem"))],timeout=60)
            os.chmod(self.root/(prefix+".key"),0o600)
        ext=self.root/"server.ext"
        write_private(ext,b"basicConstraints=critical,CA:FALSE\nkeyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectAltName=DNS:localhost\n")
        certs=self.root/"certs"
        exact(["openssl","req","-newkey","rsa:2048","-nodes","-sha256","-subj","/CN=localhost",
               "-keyout",str(certs/"server.key"),"-out",str(self.root/"server.csr")],timeout=60)
        exact(["openssl","x509","-req","-sha256","-days","2","-in",str(self.root/"server.csr"),
               "-CA",str(self.ca),"-CAkey",str(self.root/"ca.key"),"-CAcreateserial",
               "-extfile",str(ext),"-out",str(certs/"server.crt")],timeout=60)
        # Exact digest-pinned image performs only local cert-key ownership.
        # The Docker client receives no secret content. No sudo or host bind
        # outside this one new disposable cert directory.
        exact(["docker","run","--rm","--network","none","--entrypoint","sh",
               "--mount","type=bind,src="+str(certs)+",dst=/ci-certs",IMAGE,
               "-ec","chown postgres:postgres /ci-certs/server.key; chmod 0600 /ci-certs/server.key; chmod 0644 /ci-certs/server.crt"])
        argv=["docker","run","-d","--name",NAME,"--cidfile",str(self.root/"pg.cid"),
              "--label","org.fang.session-store-a1=true","--label","org.fang.session-store-a1.run="+self.run,
              "--publish","127.0.0.1:15434:5432/tcp",
              "--mount","type=bind,src="+str(certs)+",dst=/ci-certs,readonly",
              "--mount","type=bind,src="+str(self.root/"config")+",dst=/ci-conf,readonly",
              "--mount","type=bind,src="+str(self.root/"admin.password")+",dst=/ci-admin.password,readonly",
              "--env","POSTGRES_USER="+ADMIN,"--env","POSTGRES_DB=postgres",
              "--env","POSTGRES_PASSWORD_FILE=/ci-admin.password","--env","POSTGRES_INITDB_ARGS=--auth-host=scram-sha-256",
              IMAGE,"postgres","-c","config_file=/ci-conf/postgresql.conf"]
        out,err=exact(argv,timeout=120)
        require(re.fullmatch(rb"[0-9a-f]{64}\n?",out) and not err,"wrong exact disposable container start")
        self.cid=out.strip().decode("ascii")
        os.chmod(self.root/"pg.cid",0o600)
        self.inspect()
        deadline=time.monotonic()+60
        for _ in range(120):
            code,out,err=run(["docker","exec",self.cid,"pg_isready","-q","-h","/var/run/postgresql","-U",ADMIN,"-d","postgres"],timeout=3)
            if code==0 and not out and not err:
                # The entrypoint also starts a transient init server. A
                # positive socket probe alone cannot establish final TLS;
                # require final server startup through inspect/runtime query.
                code,out,err=run(["docker","exec",self.cid,"psql","-X","-qAt","-h","/var/run/postgresql","-U",ADMIN,"-d","postgres",
                    "-c","SELECT pg_catalog.current_setting('listen_addresses'), pg_catalog.current_setting('ssl');"],timeout=3)
                if code==0 and out.strip()==b"*|on" and not err: break
            if time.monotonic()>=deadline: raise AssertionError("final disposable PG17.6 startup not observed")
            time.sleep(.5)
        else:
            raise AssertionError("final disposable PG17.6 startup not observed")
        # Use local Unix admin. Suppress statement logging before any
        # password literal enters the server. Separate psql requests, exact
        # disposable role names/hex only; no shell interpolation.
        setup=("SET log_statement TO none;\nSET password_encryption TO 'scram-sha-256';\n"+
            "CREATE ROLE "+OWNER+" LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD '"+passwords[1]+"';\n"+
            "CREATE ROLE "+SERVICE+" LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD '"+passwords[2]+"';\n"+
            "CREATE ROLE "+OUTSIDE+" NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;\n"+
            "CREATE DATABASE "+DB+" OWNER "+OWNER+";\n")
        require(self.psql(setup,database="postgres")==b"","unexpected synthetic role/database output")
        del passwords,setup
        require(self.psql((PACKAGE/"fixtures/schema.sql").read_text(),role=OWNER)==b"",
                "unexpected exact fixture schema output")
        self.wait_retired()
        self.verify_settings()
        self.baseline=self.census()

    def log(self):
        out,err=exact(["docker","logs","--timestamps",self.cid],timeout=20,limit=MAX_LOG)
        require(len(out)+len(err)<=MAX_LOG,"oversized complete private PG log")
        return err

    def native(self,case,owner=None,service=None,ca=None,positive_log=False):
        allowed=("positive","catalogue","marker","wrong-installation","lock","identity","cancel",
                 "bad-tls","backend","wrong-role","wrong-db","marker-shape","owner-credential-file","service-credential-file")
        require(case in allowed,"unknown fixed native fixture case")
        self.inspect()
        pre_admission=case in ("cancel","owner-credential-file","service-credential-file")
        # Drain the known preceding local observer's complete disconnect
        # before the candidate. Otherwise a late observer log could be
        # mistaken for a candidate connection. No candidate retry.
        before=self.log() if pre_admission else None
        prior_observers=self.wait_retired()
        self.verify_consumer()
        old=self.log_after_observers(before,prior_observers) if pre_admission else self.log()
        code,out,err=run([str(self.exe),"--disposable-ci",str(owner or self.owner),str(service or self.service),
                          str(ca or self.ca),case],timeout=20)
        require(code==0 and out==b"" and err==b"","actual native consumer did not produce expected exact result")
        observers=self.wait_retired()
        current=self.log_after_observers(old,observers) if pre_admission else self.log()
        require(current.startswith(old),"private PG log changed or truncated while observing candidate")
        segment=current[len(old):]
        if positive_log:
            receipt=self.positive_log(segment)
        else:
            receipt={"log_sha256":sha(segment)}
        if pre_admission:
            require(len(observers)==1,"pre-admission refusal observed a live role or repeated backend")
            receipt.update(self.pre_admission_log(segment,observers))
            receipt["actual_log_corruption_controls"]=self.pre_admission_controls(segment,observers)
        return receipt

    def log_after_observers(self,before,observers):
        # Wait only for complete private log delivery from the independent
        # local admin PIDs actually returned by the one fixed SELECT.
        # No SQL call, candidate retry, runtime census relaxation or
        # arbitrary log bypass is performed in this loop.
        require(isinstance(before,bytes) and observers and len(observers)==len(set(observers)),
                "wrong prior local observer log identity")
        until=time.monotonic()+5
        for _ in range(100):
            current=self.log()
            require(current.startswith(before),"private local observer log truncated")
            seen=[]
            for line in current[len(before):].splitlines():
                m=LOCAL_LOG.fullmatch(line)
                if (m and m[1] in observers and m.groups()[1:3]==(ADMIN.encode(),DB.encode())
                        and m[4]==LOCAL_APP.encode() and LOCAL_DISCONNECT.fullmatch(m[5])):
                    seen.append(m[1])
            require(len(seen)==len(set(seen)),"duplicate actual local observer disconnect")
            if set(seen)==set(observers):
                return current
            if time.monotonic()>=until: break
            time.sleep(.05)
        raise AssertionError("complete local observer log delivery was not observed")

    def pre_admission_log(self,data,observers):
        require(len(observers)==1 and data.endswith(b"\n"),"wrong exact pre-admission observer roster")
        pid=observers[0]
        rows=[]
        for line in data.splitlines():
            match=LOCAL_LOG.fullmatch(line)
            # Every record in the bounded candidate/observer interval
            # must be a complete known admin Unix observation. A TCP
            # receipt, even before authentication; TLS negotiation or
            # auth failure; arbitrary role/PID; or unknown grammar fails.
            require(match is not None and match[1]==pid,"unknown or nonlocal pre-admission connection/log")
            role,db,app,msg=match.groups()[1:]
            authorized=(b"connection authorized: user="+ADMIN.encode()+b" database="+DB.encode()+
                        b" application_name="+LOCAL_APP.encode())
            if msg==b"connection received: host=[local]":
                require(role in (b"",b"[unknown]") and db in (b"",b"[unknown]") and app in (b"",b"[unknown]"),
                        "unexpected role before local observer startup")
                label="received"
            elif msg==b'connection authenticated: user="fang_store_admin" method=trust (/ci-conf/pg_hba.conf:1)':
                require(role in (b"",b"[unknown]",ADMIN.encode()) and db in (b"",b"[unknown]",DB.encode())
                        and app in (b"",b"[unknown]",LOCAL_APP.encode()),"wrong local observer authentication identity")
                label="authenticated"
            elif msg==authorized:
                require(role==ADMIN.encode() and db==DB.encode() and app in (b"",b"[unknown]",LOCAL_APP.encode()),
                        "wrong local observer authorization identity")
                label="authorized"
            elif msg==b"statement: "+RETIRE_SQL.encode():
                require((role,db,app)==(ADMIN.encode(),DB.encode(),LOCAL_APP.encode()),"wrong local observer query identity")
                label="census"
            elif LOCAL_DISCONNECT.fullmatch(msg):
                require((role,db,app)==(ADMIN.encode(),DB.encode(),LOCAL_APP.encode()),"wrong local observer disconnect identity")
                label="disconnect"
            else:
                raise AssertionError("non-observer protocol or SQL during pre-admission refusal")
            rows.append(label)
        require(rows==["received","authenticated","authorized","census","disconnect"],
                "wrong complete exact local observer event order")
        return {"actual_local_admin_observers":1,"nonlocal_connection_receipts":0,"local_observer_log_sha256":sha(data)}

    def pre_admission_controls(self,data,observers):
        # Real accepted private segment, never a stand-in. Every altered
        # variant must fail the current exact pre-admission admission.
        rows=data.splitlines(keepends=True)
        require(len(rows)==5,"wrong pre-admission control anchor")
        pid=observers[0]
        another=b"9999999999" if pid!=b"9999999999" else b"9999999998"
        variants=(
            data.replace(b"connection received: host=[local]",b"connection received: host=127.0.0.1 port=43210",1),
            rows[0].replace(b"["+pid+b"]",b"["+another+b"]",1)+data,
            data.replace(b'connection authenticated: user="fang_store_admin"',b'connection authenticated: user="arbitrary_role"',1),
            data.replace(b"method=trust",b"method=scram-sha-256",1),
            data.replace(b" application_name="+LOCAL_APP.encode()+b"\n",b" application_name="+LOCAL_APP.encode()+b" SSL enabled (protocol=TLSv1.3, cipher=TEST, bits=256)\n",1),
            rows[0].replace(b"LOG:  connection received: host=[local]",b"FATAL:  could not accept SSL connection",1)+data,
            rows[0]+data,
            data.replace(b"connection authorized: user=fang_store_admin",b"connection authorized: user=fang_store_service",1),
            b"".join(rows[:-1]),
            data.replace(b"statement: "+RETIRE_SQL.encode(),b"statement: SELECT 1;",1),
            data+b"unknown connection diagnostic\n")
        for changed in variants:
            require(changed!=data,"unchanged pre-admission log control")
            try:
                self.pre_admission_log(changed,observers)
            except AssertionError:
                pass
            else:
                raise AssertionError("corrupt actual pre-admission connection log accepted")
        require(self.pre_admission_log(data,observers)["nonlocal_connection_receipts"]==0,
                "restored exact pre-admission log differs")
        return len(variants)

    def verify_consumer(self):
        require(sha_file(self.exe.resolve(strict=True),64*1024*1024)==self.exe_digest,
                "consumer changed after verified publication")

    def positive_log(self,data):
        # Only server-side PostgreSQL log records, with exact known role,
        # DB and pid. Raw log remains private. No SQL parameter/row values
        # are retained. The candidate must complete both independent roles
        # on two actual PIDs, in order, and retire owner before service.
        pid_re=rb"\[([1-9][0-9]{0,9})\] user=([^ ]*) db=([^ ]*) app=.*? LOG:  (.*)$"
        # Prefix of PG's std log may use tabs after severity; require
        # explicit role/db and exact fixed message grammar.
        patterns={
            "begin":rb"(?:statement:|execute <unnamed>:) BEGIN",
            "settings":rb"(?:statement:|execute <unnamed>:) SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",
            "path":rb"(?:statement:|execute <unnamed>:) SET LOCAL search_path TO pg_catalog",
            "row_security":rb"(?:statement:|execute <unnamed>:) SET LOCAL row_security TO off",
            "try_lock":rb"(?:statement:|execute <unnamed>:) SELECT pg_catalog.pg_try_advisory_lock\(\$1::pg_catalog.int8\) AS locked",
            "marker":rb"(?:statement:|execute <unnamed>:) SELECT singleton,schema_version,installation_id FROM fang_session_store_a1.store_meta ORDER BY singleton",
            "rollback":rb"(?:statement:|execute <unnamed>:) ROLLBACK",
            "unlock":rb"(?:statement:|execute <unnamed>:) SELECT pg_catalog.pg_advisory_unlock\(\$1::pg_catalog.int8\) AS unlocked",
        }
        seen={OWNER.encode():{},SERVICE.encode():{}}
        auth={}
        for i,line in enumerate(data.splitlines()):
            m=re.search(pid_re,line)
            if not m: continue
            pid,role,db,msg=m.groups()
            if re.fullmatch(rb'connection authenticated: identity="'+OWNER.encode()+rb'" method=scram-sha-256 \(.*\)',msg):
                require(pid not in auth,"duplicate observed authentication")
                auth[pid]=(OWNER.encode(),i)
            if re.fullmatch(rb'connection authenticated: identity="'+SERVICE.encode()+rb'" method=scram-sha-256 \(.*\)',msg):
                require(pid not in auth,"duplicate observed authentication")
                auth[pid]=(SERVICE.encode(),i)
            if role not in seen or db!=DB.encode(): continue
            entry=seen[role]
            require(not entry or entry["pid"]==pid,"duplicate actual role PID")
            if not entry: entry["pid"]=pid
            label=None
            if re.fullmatch(rb"connection authorized: user="+role+rb" database="+DB.encode()+
                            rb"(?: application_name=[^ ]+)? SSL enabled \(protocol=TLSv1\.[23], cipher=[^,]+, bits=[0-9]+\)",msg):
                label="authorized"
            elif re.fullmatch(rb"disconnection: session time: [^ ]+ user="+role+rb" database="+DB.encode()+rb" host=[^ ]+(?: port=[0-9]+)?",msg):
                label="disconnect"
            else:
                for key,pattern in patterns.items():
                    if re.fullmatch(pattern,msg):
                        label=key
                        break
                if msg.startswith(b"execute <unnamed>: WITH") or msg.startswith(b"statement: WITH"):
                    label="catalog"
            if label:
                require(label not in entry,"duplicate selected positive query/role event")
                entry[label]=i
        order=("authorized","try_lock","begin","settings","path","row_security","catalog","marker","rollback","unlock","disconnect")
        for role,events in seen.items():
            require(set(events)=={"pid",*order} and auth.get(events["pid"],(None,-1))[0]==role,
                    "missing exact actual TLS/SCRAM/rollback/unlock/retirement event")
            rows=[auth[events["pid"]][1],*(events[key] for key in order)]
            require(rows==sorted(set(rows)),"wrong actual selected role event order")
        owner,service=seen[OWNER.encode()],seen[SERVICE.encode()]
        require(owner["pid"]!=service["pid"] and len(auth)==2 and set(auth)=={owner["pid"],service["pid"]}
                and owner["disconnect"]<auth[service["pid"]][1],
                "wrong exact two role authentications or actual owner retirement order")
        return {"role_count":2,"separate_pids":True,"tls_scram":True,"rollback_unlock":True,
                "owner_retired_before_service":True,"log_sha256":sha(data)}

    def positive(self,label):
        receipt=self.native("positive",positive_log=True)
        require(self.census()==self.baseline,"positive fixture changed exact data")
        self.events.append({"case":label,"native":"positive",**receipt})

    @contextlib.contextmanager
    def changed(self,create,restore,role=OWNER,observe=None):
        require(self.psql(create,role)==b"","unexpected disposable mutation output")
        try:
            if observe is not None:
                require(self.psql(observe)==b"t","actual disposable mutation not observed")
            self.wait_retired()
            yield
        finally:
            require(self.psql(restore,role)==b"","unexpected fixed fixture restore output")
            self.wait_retired()

    def controls(self):
        self.verify_expressions()
        self.positive("initial")
        owner,service,outside=OWNER,SERVICE,OUTSIDE
        cases=(
            ("service-createrole",f"ALTER ROLE {service} CREATEROLE;",f"ALTER ROLE {service} NOCREATEROLE;",ADMIN,
             f"SELECT rolcreaterole FROM pg_catalog.pg_roles WHERE rolname='{service}';"),
            ("owner-inherit",f"ALTER ROLE {owner} INHERIT;",f"ALTER ROLE {owner} NOINHERIT;",ADMIN,
             f"SELECT rolinherit FROM pg_catalog.pg_roles WHERE rolname='{owner}';"),
            ("service-member",f"GRANT {outside} TO {service};",f"REVOKE {outside} FROM {service};",ADMIN,
             f"SELECT pg_catalog.pg_has_role('{service}','{outside}','MEMBER');"),
            ("service-member-reverse",f"GRANT {service} TO {outside};",f"REVOKE {service} FROM {outside};",ADMIN,
             f"SELECT pg_catalog.pg_has_role('{outside}','{service}','MEMBER');"),
            ("owner-member",f"GRANT {outside} TO {owner};",f"REVOKE {outside} FROM {owner};",ADMIN,
             f"SELECT pg_catalog.pg_has_role('{owner}','{outside}','MEMBER');"),
            ("owner-member-reverse",f"GRANT {owner} TO {outside};",f"REVOKE {owner} FROM {outside};",ADMIN,
             f"SELECT pg_catalog.pg_has_role('{outside}','{owner}','MEMBER');"),
            ("role-setting",f"ALTER ROLE {service} SET search_path TO public;",f"ALTER ROLE {service} RESET search_path;",ADMIN,
             f"SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_db_role_setting s JOIN pg_catalog.pg_roles r ON r.oid=s.setrole WHERE r.rolname='{service}');"),
            ("default-acl",f"ALTER DEFAULT PRIVILEGES GRANT SELECT ON TABLES TO {service};",
             f"ALTER DEFAULT PRIVILEGES REVOKE SELECT ON TABLES FROM {service};",OWNER,
             f"SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_default_acl a JOIN pg_catalog.pg_roles r ON r.oid=a.defaclrole WHERE r.rolname='{owner}');"),
            ("public-connect","GRANT CONNECT ON DATABASE fang_store_ci TO PUBLIC;","REVOKE CONNECT ON DATABASE fang_store_ci FROM PUBLIC;",OWNER,
             "SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_database d,LATERAL pg_catalog.aclexplode(d.datacl) a WHERE d.datname='fang_store_ci' AND a.grantee=0 AND a.privilege_type='CONNECT');"),
            ("outsider-connect",f"GRANT CONNECT ON DATABASE fang_store_ci TO {outside};",f"REVOKE CONNECT ON DATABASE fang_store_ci FROM {outside};",OWNER,
             f"SELECT pg_catalog.has_database_privilege('{outside}','fang_store_ci','CONNECT');"),
            ("service-temp",f"GRANT TEMPORARY ON DATABASE fang_store_ci TO {service};",f"REVOKE TEMPORARY ON DATABASE fang_store_ci FROM {service};",OWNER,
             f"SELECT pg_catalog.has_database_privilege('{service}','fang_store_ci','TEMP');"),
            ("service-db-create",f"GRANT CREATE ON DATABASE fang_store_ci TO {service};",f"REVOKE CREATE ON DATABASE fang_store_ci FROM {service};",OWNER,
             f"SELECT pg_catalog.has_database_privilege('{service}','fang_store_ci','CREATE');"),
            ("public-schema",f"GRANT USAGE ON SCHEMA {NS} TO PUBLIC;",f"REVOKE USAGE ON SCHEMA {NS} FROM PUBLIC;",OWNER,
             f"SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_namespace n,LATERAL pg_catalog.aclexplode(n.nspacl) a WHERE n.nspname='{NS}' AND a.grantee=0);"),
            ("outside-schema",f"GRANT USAGE ON SCHEMA {NS} TO {outside};",f"REVOKE USAGE ON SCHEMA {NS} FROM {outside};",OWNER,
             f"SELECT pg_catalog.has_schema_privilege('{outside}','{NS}','USAGE');"),
            ("service-schema-create",f"GRANT CREATE ON SCHEMA {NS} TO {service};",f"REVOKE CREATE ON SCHEMA {NS} FROM {service};",OWNER,
             f"SELECT pg_catalog.has_schema_privilege('{service}','{NS}','CREATE');"),
            ("public-table",f"GRANT SELECT ON {NS}.account_scope TO PUBLIC;",f"REVOKE SELECT ON {NS}.account_scope FROM PUBLIC;",OWNER,
             f"SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace,LATERAL pg_catalog.aclexplode(c.relacl) a WHERE n.nspname='{NS}' AND c.relname='account_scope' AND a.grantee=0);"),
            ("outside-table",f"GRANT SELECT ON {NS}.account_scope TO {outside};",f"REVOKE SELECT ON {NS}.account_scope FROM {outside};",OWNER,
             f"SELECT pg_catalog.has_table_privilege('{outside}','{NS}.account_scope','SELECT');"),
            ("outside-column",f"GRANT SELECT(tenant_id) ON {NS}.account_scope TO {outside};",f"REVOKE SELECT(tenant_id) ON {NS}.account_scope FROM {outside};",OWNER,
             f"SELECT pg_catalog.has_column_privilege('{outside}','{NS}.account_scope','tenant_id','SELECT');"),
            ("service-extra-select",f"GRANT SELECT(total_retained) ON {NS}.store_meta TO {service};",f"REVOKE SELECT(total_retained) ON {NS}.store_meta FROM {service};",OWNER,
             f"SELECT pg_catalog.has_column_privilege('{service}','{NS}.store_meta','total_retained','SELECT');"),
            ("service-grant-option",f"GRANT SELECT(singleton) ON {NS}.store_meta TO {service} WITH GRANT OPTION;",
             f"REVOKE GRANT OPTION FOR SELECT(singleton) ON {NS}.store_meta FROM {service};",OWNER,
             f"SELECT pg_catalog.has_column_privilege('{service}','{NS}.store_meta','singleton','SELECT WITH GRANT OPTION');"),
            ("service-insert",f"GRANT INSERT ON {NS}.account_scope TO {service};",f"REVOKE INSERT ON {NS}.account_scope FROM {service};",OWNER,
             f"SELECT pg_catalog.has_table_privilege('{service}','{NS}.account_scope','INSERT');"),
            ("service-update",f"GRANT UPDATE ON {NS}.account_scope TO {service};",f"REVOKE UPDATE ON {NS}.account_scope FROM {service};",OWNER,
             f"SELECT pg_catalog.has_table_privilege('{service}','{NS}.account_scope','UPDATE');"),
            ("service-delete",f"GRANT DELETE ON {NS}.account_scope TO {service};",f"REVOKE DELETE ON {NS}.account_scope FROM {service};",OWNER,
             f"SELECT pg_catalog.has_table_privilege('{service}','{NS}.account_scope','DELETE');"),
            ("db-owner",f"ALTER DATABASE {DB} OWNER TO {outside}; GRANT CONNECT ON DATABASE {DB} TO {owner};",f"REVOKE CONNECT ON DATABASE {DB} FROM {owner}; ALTER DATABASE {DB} OWNER TO {owner};",ADMIN,
             f"SELECT datdba=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='{outside}') FROM pg_catalog.pg_database WHERE datname='{DB}';"),
            ("extra-relation",f"CREATE TABLE {NS}.fixture_extra (id int4);",f"DROP TABLE {NS}.fixture_extra;",OWNER,
             f"SELECT pg_catalog.to_regclass('{NS}.fixture_extra') IS NOT NULL;"),
            ("extra-function",f"CREATE FUNCTION {NS}.fixture_extra() RETURNS int4 LANGUAGE SQL IMMUTABLE AS 'SELECT 1';",
             f"DROP FUNCTION {NS}.fixture_extra();",OWNER,
             f"SELECT pg_catalog.to_regprocedure('{NS}.fixture_extra()') IS NOT NULL;"),
            ("extra-type",f"CREATE TYPE {NS}.fixture_extra AS ENUM ('x');",f"DROP TYPE {NS}.fixture_extra;",OWNER,
             f"SELECT pg_catalog.to_regtype('{NS}.fixture_extra') IS NOT NULL;"),
            ("extra-operator",f"CREATE OPERATOR {NS}.## (FUNCTION=pg_catalog.int4eq, LEFTARG=int4, RIGHTARG=int4);",
             f"DROP OPERATOR {NS}.## (int4,int4);",OWNER,
             f"SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_operator o JOIN pg_catalog.pg_namespace n ON n.oid=o.oprnamespace WHERE n.nspname='{NS}' AND o.oprname='##');"),
            ("column-nullable",f"ALTER TABLE {NS}.store_meta ALTER COLUMN total_retained DROP NOT NULL;",
             f"ALTER TABLE {NS}.store_meta ALTER COLUMN total_retained SET NOT NULL;",OWNER,
             f"SELECT NOT attnotnull FROM pg_catalog.pg_attribute WHERE attrelid='{NS}.store_meta'::regclass AND attname='total_retained';"),
            ("column-default",f"ALTER TABLE {NS}.account_scope ALTER COLUMN retained_count SET DEFAULT 0;",
             f"ALTER TABLE {NS}.account_scope ALTER COLUMN retained_count DROP DEFAULT;",OWNER,
             f"SELECT atthasdef FROM pg_catalog.pg_attribute WHERE attrelid='{NS}.account_scope'::regclass AND attname='retained_count';"),
            ("column-name",f"ALTER TABLE {NS}.account_scope RENAME COLUMN credential_epoch TO fixture_epoch;",
             f"ALTER TABLE {NS}.account_scope RENAME COLUMN fixture_epoch TO credential_epoch;",OWNER,
             f"SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_attribute WHERE attrelid='{NS}.account_scope'::regclass AND attname='fixture_epoch');"),
            ("check-expression",f"ALTER TABLE {NS}.store_meta DROP CONSTRAINT store_meta_retained, ADD CONSTRAINT store_meta_retained CHECK(total_retained>0);",
             f"ALTER TABLE {NS}.store_meta DROP CONSTRAINT store_meta_retained, ADD CONSTRAINT store_meta_retained CHECK(total_retained>=0);",OWNER,
             f"SELECT pg_catalog.pg_get_expr(conbin,conrelid)='(total_retained > 0)' FROM pg_catalog.pg_constraint WHERE conrelid='{NS}.store_meta'::regclass AND conname='store_meta_retained';"),
            ("missing-check",f"ALTER TABLE {NS}.store_meta DROP CONSTRAINT store_meta_version;",
             f"ALTER TABLE {NS}.store_meta ADD CONSTRAINT store_meta_version CHECK(schema_version=1);",OWNER,
             f"SELECT NOT EXISTS(SELECT 1 FROM pg_catalog.pg_constraint WHERE conrelid='{NS}.store_meta'::regclass AND conname='store_meta_version');"),
            ("extra-index",f"CREATE INDEX fixture_extra ON {NS}.account_scope (account_id);",
             f"DROP INDEX {NS}.fixture_extra;",OWNER,f"SELECT pg_catalog.to_regclass('{NS}.fixture_extra') IS NOT NULL;"),
            ("index-order",f"DROP INDEX {NS}.session_digest_cleanup; CREATE INDEX session_digest_cleanup ON {NS}.session_digest(account_id,tenant_id,expires_at_seconds,session_profile,key_id,token_digest);",
             f"DROP INDEX {NS}.session_digest_cleanup; CREATE INDEX session_digest_cleanup ON {NS}.session_digest(tenant_id,account_id,expires_at_seconds,session_profile,key_id,token_digest);",OWNER,
             f"SELECT indkey::text='5 4 7 1 2 3' FROM pg_catalog.pg_index WHERE indexrelid='{NS}.session_digest_cleanup'::regclass;"),
            ("partial-index",f"DROP INDEX {NS}.session_digest_cleanup; CREATE INDEX session_digest_cleanup ON {NS}.session_digest(tenant_id,account_id,expires_at_seconds,session_profile,key_id,token_digest) WHERE NOT revoked;",
             f"DROP INDEX {NS}.session_digest_cleanup; CREATE INDEX session_digest_cleanup ON {NS}.session_digest(tenant_id,account_id,expires_at_seconds,session_profile,key_id,token_digest);",OWNER,
             f"SELECT indpred IS NOT NULL FROM pg_catalog.pg_index WHERE indexrelid='{NS}.session_digest_cleanup'::regclass;"),
            ("foreign-key-action",f"ALTER TABLE {NS}.session_digest DROP CONSTRAINT session_digest_scope, ADD CONSTRAINT session_digest_scope FOREIGN KEY(tenant_id,account_id) REFERENCES {NS}.account_scope(tenant_id,account_id) ON UPDATE NO ACTION ON DELETE RESTRICT;",
             f"ALTER TABLE {NS}.session_digest DROP CONSTRAINT session_digest_scope, ADD CONSTRAINT session_digest_scope FOREIGN KEY(tenant_id,account_id) REFERENCES {NS}.account_scope(tenant_id,account_id) ON UPDATE RESTRICT ON DELETE RESTRICT;",OWNER,
             f"SELECT confupdtype='a' FROM pg_catalog.pg_constraint WHERE conrelid='{NS}.session_digest'::regclass AND conname='session_digest_scope';"),
            ("trigger-disable",f"ALTER TABLE {NS}.session_digest DISABLE TRIGGER ALL;",
             f"ALTER TABLE {NS}.session_digest ENABLE TRIGGER ALL;",ADMIN,
             f"SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_trigger WHERE tgrelid='{NS}.session_digest'::regclass AND tgenabled='D');"),
            ("rls",f"ALTER TABLE {NS}.account_scope ENABLE ROW LEVEL SECURITY;",
             f"ALTER TABLE {NS}.account_scope DISABLE ROW LEVEL SECURITY;",OWNER,
             f"SELECT relrowsecurity FROM pg_catalog.pg_class WHERE oid='{NS}.account_scope'::regclass;"),
            ("rewrite",f"CREATE RULE fixture_extra AS ON DELETE TO {NS}.account_scope DO INSTEAD NOTHING;",
             f"DROP RULE fixture_extra ON {NS}.account_scope;",OWNER,
             f"SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_rewrite WHERE ev_class='{NS}.account_scope'::regclass AND rulename='fixture_extra');"),
        )
        require(tuple(row[0] for row in cases)==CATALOG_CASES,"wrong exact finite catalogue control roster")
        for name,create,restore,role,observe in cases:
            with self.changed("BEGIN; "+create+" COMMIT;","BEGIN; "+restore+" COMMIT;",role,observe):
                event=self.native("catalogue")
                self.events.append({"case":name,"native":"catalogue","actual_mutation_observed":True,**event})
            self.positive("restored-"+name)
        # Added/dropped columns leave physical attisdropped slots, so
        # exact restoration requires recreation of only the three known
        # disposable A1 tables from their sealed fixture, not DROP CASCADE.
        for label,sql,observe in (
            ("extra-column",f"ALTER TABLE {NS}.store_meta ADD COLUMN fixture_extra int4;",
             f"SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_attribute WHERE attrelid='{NS}.store_meta'::regclass AND attname='fixture_extra');"),
            ("missing-column",f"ALTER TABLE {NS}.account_scope DROP COLUMN credential_epoch;",
             f"SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_attribute WHERE attrelid='{NS}.account_scope'::regclass AND attisdropped);")):
            require(self.psql(sql,OWNER)==b"" and self.psql(observe)==b"t","actual column drift not observed")
            try:
                self.events.append({"case":label,"native":"catalogue","actual_mutation_observed":True,**self.native("catalogue")})
            finally:
                self.recreate_schema()
            self.positive("restored-"+label)
        # Exact previously reviewed wildcard near-misses.
        for name in ("pgXtempYoutside","pgXtoastYtempZoutside"):
            create=f'CREATE SCHEMA "{name}" AUTHORIZATION {owner}; GRANT USAGE ON SCHEMA "{name}" TO {service};'
            restore=f'REVOKE USAGE ON SCHEMA "{name}" FROM {service}; DROP SCHEMA "{name}";'
            observe=f"SELECT pg_catalog.has_schema_privilege('{service}','{name}','USAGE');"
            with self.changed("BEGIN; "+create+" COMMIT;","BEGIN; "+restore+" COMMIT;",OWNER,observe):
                self.events.append({"case":name,"native":"catalogue","actual_mutation_observed":True,**self.native("catalogue")})
            require(self.psql(f"SELECT count(*) FROM pg_catalog.pg_namespace WHERE nspname='{name}';")==b"0",
                    "unexpected extra schema after exact restoration")
            self.positive("restored-"+name)
        # Source-known marker and network/protocol refusal controls.
        for case in ("wrong-installation","cancel","bad-tls","wrong-role","wrong-db"):
            self.events.append({"case":case,"native":case,**self.native(case)})
            self.positive("restored-"+case)
        with self.changed(f"UPDATE {NS}.store_meta SET installation_id=72;",
                          f"UPDATE {NS}.store_meta SET installation_id=71;",OWNER,
                          f"SELECT installation_id=72 FROM {NS}.store_meta;"):
            self.events.append({"case":"marker-drift","native":"marker",**self.native("marker")})
        self.positive("restored-marker-drift")
        with self.changed(f"DELETE FROM {NS}.store_meta;",
                          f"INSERT INTO {NS}.store_meta VALUES (1,1,71,1);",OWNER,
                          f"SELECT count(*)=0 FROM {NS}.store_meta;"):
            self.events.append({"case":"marker-missing","native":"marker-shape",**self.native("marker-shape")})
        self.positive("restored-marker-missing")
        wrong=self.root/"wrong.password"
        write_private(wrong,secrets.token_hex(32).encode())
        for label,kwargs in (("owner-bad-secret",{"owner":wrong}),("service-bad-secret",{"service":wrong}),
                             ("bad-ca",{"ca":self.root/"wrong-ca.pem"})):
            self.events.append({"case":label,"native":"backend",**self.native("backend",**kwargs)})
            self.positive("restored-"+label)
        for label,config,hba,ssl_on,trust in (
            ("no-tls",CONFIG.replace("ssl = on","ssl = off"),HBA.replace("hostssl","hostnossl"),False,False),
            ("trust-auth",CONFIG,HBA.replace("scram-sha-256","trust"),True,True)):
            replace_file(self.config,config.encode())
            replace_file(self.hba,hba.encode())
            try:
                self.reload(ssl_on,trust)
                self.events.append({"case":label,"native":"backend",**self.native("backend")})
            finally:
                replace_file(self.config,CONFIG.encode())
                replace_file(self.hba,HBA.encode())
                self.reload(True,False)
            self.positive("restored-"+label)
        # Source-approved bounded credential controls and held lock are
        # separately checked; no arbitrary credential paths.
        self.credentials()
        self.held_lock()
        self.interrupted_catalogue()
        self.identity_control()
        self.verify_expressions()
        self.positive("final")

    def reload(self,ssl_on,trust):
        require(self.psql("SELECT pg_catalog.pg_reload_conf();",database="postgres")==b"t",
                "actual private PG reload refused")
        deadline=time.monotonic()+5
        for _ in range(100):
            value=self.psql("SHOW ssl;",database="postgres")
            if value==(b"on" if ssl_on else b"off"):
                self.verify_settings(ssl_on,trust)
                return
            if time.monotonic()>=deadline: break
            time.sleep(.05)
        raise AssertionError("exact disposable PG TLS mode did not reload")

    def credentials(self):
        with tempfile.TemporaryDirectory(prefix="credential-controls-",dir=self.root) as raw:
            root=Path(raw)
            empty,over,public,fifo,link=(root/name for name in ("empty","overflow","public","fifo","symlink"))
            write_private(empty,b"")
            write_private(over,b"x"*1025)
            write_private(public,b"synthetic-only",0o644)
            os.mkfifo(fifo,0o600)
            os.symlink(self.owner,link)
            for path in (empty,over,public,fifo,link):
                for which,kw in (("owner",{"owner":path}),("service",{"service":path})):
                    case=which+"-credential-file"
                    self.events.append({"case":which+"-"+path.name,"native":case,**self.native(case,**kw)})
                    require(self.census()==self.baseline,"credential refusal changed exact data")
        self.positive("restored-credentials")

    def held_lock(self):
        # Fixed disposable local admin holds exact A1 key; role census
        # remains unaffected. A separate local admin observes the lock.
        lock_sql=f"SELECT pg_catalog.pg_advisory_lock({KEY}); SELECT pg_catalog.pg_sleep(120);"
        with tempfile.TemporaryFile() as out,tempfile.TemporaryFile() as err:
            argv=["docker","exec","-i",self.cid,"psql","-X","-qAt","-h","/var/run/postgresql","-v","ON_ERROR_STOP=1","-U",ADMIN,"-d",DB]
            def capped():
                resource.setrlimit(resource.RLIMIT_FSIZE,(8192,8192))
            with subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=out,stderr=err,preexec_fn=capped) as process:
                pid=None
                try:
                    process.stdin.write(lock_sql.encode())
                    process.stdin.close()
                    deadline=time.monotonic()+5
                    key_hi,key_lo=KEY>>32,KEY&0xffffffff
                    sql=(f"SELECT a.pid FROM pg_catalog.pg_stat_activity a JOIN pg_catalog.pg_locks l ON a.pid=l.pid "
                         f"WHERE a.usename='{ADMIN}' AND a.datname='{DB}' AND l.locktype='advisory' AND l.granted "
                         f"AND l.classid={key_hi}::oid AND l.objid={key_lo}::oid AND l.objsubid=1;")
                    for _ in range(100):
                        got=self.psql(sql)
                        if re.fullmatch(rb"[1-9][0-9]{0,9}",got):
                            pid=int(got)
                            break
                        require(got==b"","wrong exact held-lock observer")
                        if time.monotonic()>=deadline: break
                        time.sleep(.05)
                    require(pid is not None,"actual disposable held advisory lock not observed")
                    self.events.append({"case":"held-lock","native":"lock","actual_held_lock":True,**self.native("lock")})
                finally:
                    if pid is not None:
                        # Terminate only the observed exact own admin lock
                        # session, validated again in the same fixed query.
                        require(self.psql("SELECT pg_catalog.pg_terminate_backend(pid,5000) FROM ("+sql.rstrip(";")+") a WHERE pid="+str(pid)+";")==b"t",
                                "own disposable held lock session did not retire")
                    else:
                        process.terminate()
                    process.wait(timeout=10)
        require(self.psql(sql)==b"","actual held advisory lock not released")
        self.positive("restored-held-lock")

    def recreate_schema(self):
        require(self.psql("BEGIN; DROP TABLE "+NS+".session_digest; DROP TABLE "+NS+".account_scope; "
                          "DROP TABLE "+NS+".store_meta; DROP SCHEMA "+NS+"; COMMIT;",OWNER)==b"",
                "exact disposable schema recreation cleanup refused")
        require(sha_file(PACKAGE/"fixtures/schema.sql",65536)==SCHEMA_SHA,"changed sealed recreation source")
        require(self.psql((PACKAGE/"fixtures/schema.sql").read_text(),OWNER)==b"",
                "exact disposable schema recreation refused")
        self.wait_retired()
        require(self.census()==self.baseline,"recreated exact synthetic data changed")
        self.verify_expressions()

    def verify_expressions(self):
        # The independent actual PG17.6 deparser must emit the exact
        # previously source-reviewed 20 check expressions. No permissive
        # normalization, no unsupported wording fallback. The output
        # contains synthetic fixed schema/constraint names only.
        actual=self.psql("SET search_path TO pg_catalog; SELECT c.conname||'|'||pg_catalog.pg_get_expr(c.conbin,c.conrelid) "
                         "FROM pg_catalog.pg_constraint c JOIN pg_catalog.pg_class t ON t.oid=c.conrelid "
                         "JOIN pg_catalog.pg_namespace n ON n.oid=t.relnamespace WHERE n.nspname='fang_session_store_a1' "
                         "AND c.contype='c' ORDER BY c.conname;")
        expected=b"account_scope_account|(account_id > 0)\naccount_scope_epoch|(credential_epoch >= 0)\naccount_scope_floor|(clock_floor_seconds >= 0)\naccount_scope_retained|(retained_count >= 0)\naccount_scope_revision|(verifier_revision >= 0)\naccount_scope_tenant|(tenant_id > 0)\nsession_digest_account|(account_id > 0)\nsession_digest_epoch|(credential_epoch >= 0)\nsession_digest_expiry|(expires_at_seconds > issued_at_seconds)\nsession_digest_issued|(issued_at_seconds >= 0)\nsession_digest_key|(key_id > 0)\nsession_digest_limit|(issued_limit_seconds > 0)\nsession_digest_profile|((session_profile >= 1) AND (session_profile <= 2))\nsession_digest_tenant|(tenant_id > 0)\nsession_digest_width|(octet_length(token_digest) = 32)\nsession_digest_window|(((expires_at_seconds)::numeric - (issued_at_seconds)::numeric) <= (issued_limit_seconds)::numeric)\nstore_meta_installation|(installation_id > 0)\nstore_meta_retained|(total_retained >= 0)\nstore_meta_singleton|(singleton = 1)\nstore_meta_version|(schema_version = 1)"
        require(actual==expected,"actual PG17.6 expressions differ from exact reviewed catalogue")
        result=sha(actual)
        if hasattr(self,"expression_digest"):
            require(result==self.expression_digest,"restored actual PG17.6 expression roster changed")
        self.expression_digest=result

    @contextlib.contextmanager
    def held_session(self,role,sql,observer):
        # Bound actual disposable local backend; independent observer uses
        # fixed PG catalog identity of the exact held operation. Cleanup
        # never terminates an unrelated or caller-selected process.
        require(role in (ADMIN,OWNER),"wrong held disposable role")
        argv=["docker","exec","-i",self.cid,"psql","-X","-qAt","-h","/var/run/postgresql","-v","ON_ERROR_STOP=1","-U",role,"-d",DB]
        def capped():
            resource.setrlimit(resource.RLIMIT_FSIZE,(8192,8192))
        with tempfile.TemporaryFile() as out,tempfile.TemporaryFile() as err:
            with subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=out,stderr=err,preexec_fn=capped) as process:
                pid=None
                try:
                    process.stdin.write(sql.encode())
                    process.stdin.close()
                    deadline=time.monotonic()+5
                    for _ in range(100):
                        got=self.psql(observer)
                        if re.fullmatch(rb"[1-9][0-9]{0,9}",got):
                            pid=int(got)
                            break
                        require(got==b"","wrong exact held fixture observer")
                        if time.monotonic()>=deadline: break
                        time.sleep(.05)
                    require(pid is not None,"actual disposable held operation not observed")
                    yield pid
                finally:
                    if pid is not None:
                        require(self.psql("SELECT pg_catalog.pg_terminate_backend(pid,5000) FROM ("+observer.rstrip(";")+
                                          ") a WHERE pid="+str(pid)+";")==b"t",
                                "own exact held fixture operation did not terminate")
                    elif process.poll() is None:
                        process.terminate()
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)
                        raise AssertionError("bounded held fixture client did not exit") from None

    @contextlib.contextmanager
    def candidate_process(self,case,extra=()):
        require(case in ("deadline","transport","late-cancel","identity"),"wrong interrupted candidate case")
        self.inspect()
        self.verify_consumer()
        argv=[str(self.exe),"--disposable-ci",str(self.owner),str(self.service),str(self.ca),case,*map(str,extra)]
        def capped():
            resource.setrlimit(resource.RLIMIT_FSIZE,(8192,8192))
        with tempfile.TemporaryFile() as out,tempfile.TemporaryFile() as err:
            with subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=out,stderr=err,preexec_fn=capped) as process:
                try:
                    yield process
                    require(process.wait(timeout=25)==0 and out.tell()==err.tell()==0,
                            "exact interrupted candidate result refused")
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=5)

    def catalogue_query(self):
        # The predecessor CATALOG itself acquires AccessShareLock while
        # deparsing constraints on store_meta (PG17.6 ruleutils.c,
        # try_relation_open in pg_get_expr_worker). A held AccessExclusive
        # lock blocks this operation BEFORE the later MARKER query.
        # Select the complete reviewed production constant, not an
        # independently guessed prefix or synthetic SQL string.
        path=PACKAGE/"src/catalog.rt"
        require(sha_file(path,65536)==CATALOG_SOURCE_SHA,"wrong exact production catalogue source")
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as f:
            data=f.read(65537)
        require(len(data)<=65536 and sha(data)==CATALOG_SOURCE_SHA,"catalogue source changed during exact read")
        found=re.findall(rb'^pub\(super\) const CATALOG: &str = "([\s\S]*?)";\n',data,re.MULTILINE)
        require(len(found)==1 and len(found[0])==CATALOG_SQL_BYTES<ACTIVITY_QUERY_SIZE
                and sha(found[0])==CATALOG_SQL_SHA and b"\\" not in found[0],
                "wrong complete source-bound catalogue query bytes")
        return found[0]

    def interrupted_catalogue(self):
        query=self.catalogue_query()
        held=("SELECT a.pid FROM pg_catalog.pg_stat_activity a JOIN pg_catalog.pg_locks l ON a.pid=l.pid "
              "WHERE a.usename='fang_store_admin' AND a.datname='fang_store_ci' AND l.locktype='relation' "
              "AND l.database=(SELECT oid FROM pg_catalog.pg_database WHERE datname='fang_store_ci') "
              "AND l.relation='fang_session_store_a1.store_meta'::regclass AND l.mode='AccessExclusiveLock' AND l.granted "
              "AND a.query='SELECT pg_catalog.pg_sleep(120);';")
        # Full exact bytea comparison of the actual activity query, not
        # a truncated prefix or a collation-sensitive comparison. The
        # fixed PG17.6 track_activity_query_size is verified as 32768
        # while the entire source query is 16958 ASCII bytes.
        blocked=("SELECT a.pid FROM pg_catalog.pg_stat_activity a JOIN pg_catalog.pg_locks l ON a.pid=l.pid "
                 "WHERE a.usename='fang_store_owner' AND a.datname='fang_store_ci' AND a.wait_event_type='Lock' "
                 "AND l.locktype='relation' AND l.database=(SELECT oid FROM pg_catalog.pg_database WHERE datname='fang_store_ci') "
                 "AND l.relation='fang_session_store_a1.store_meta'::regclass "
                 "AND l.mode='AccessShareLock' AND NOT l.granted "
                 "AND pg_catalog.octet_length(a.query)="+str(CATALOG_SQL_BYTES)+
                 " AND pg_catalog.convert_to(a.query,'UTF8')=pg_catalog.decode('"+query.hex()+"','hex')")
        for case in ("late-cancel","deadline","transport"):
            signal=self.root/("catalogue-"+case+".signal")
            ack=self.root/("catalogue-"+case+".ack")
            extra=(signal,ack) if case=="late-cancel" else ()
            self.wait_retired()
            old=self.log()
            with self.candidate_process_after_held(case,extra,held,blocked,signal,ack) as observed:
                require(observed["actual_owner_catalogue_lock_wait"] and observed["exact_blocker_pid_bound"]
                        and observed["catalogue_query_sha256"]==CATALOG_SQL_SHA,
                        "wrong exact source-bound catalogue lock witness")
            current=self.log()
            require(current.startswith(old),"private interrupted PG log was truncated")
            self.wait_retired()
            require(self.census()==self.baseline,"interrupted candidate changed data or retained resource")
            self.events.append({"case":case,"native":case,**observed,
                "cancel_acknowledged_before_release":case=="late-cancel","exact_backend_terminated":case=="transport",
                "log_sha256":sha(current[len(old):])})
            self.positive("restored-"+case)

    @contextlib.contextmanager
    def candidate_process_after_held(self,case,extra,held,blocked,signal,ack):
        # Enter held session first, then candidate; release held session
        # while candidate is still alive only for late cancellation.
        # ExitStack's explicit close makes that ordering auditable.
        with contextlib.ExitStack() as held_stack:
            held_pid=held_stack.enter_context(self.held_session(ADMIN,
                "BEGIN;\nLOCK TABLE fang_session_store_a1.store_meta IN ACCESS EXCLUSIVE MODE;\nSELECT pg_catalog.pg_sleep(120);\n",held))
            # The exact observed owner's ungranted AccessShareLock must
            # be blocked by this actual held admin PID. The same complete
            # source/CID/lock/PID predicate is revalidated for transport
            # termination; no arbitrary process may be selected.
            require(type(held_pid) is int and held_pid>0,"wrong exact held admin PID")
            blocked=blocked+" AND "+str(held_pid)+"=ANY(pg_catalog.pg_blocking_pids(a.pid));"
            with self.candidate_process(case,extra) as process:
                deadline=time.monotonic()+(2.5 if case=="deadline" else 5)
                pid=None
                for _ in range(100):
                    got=self.psql(blocked)
                    if re.fullmatch(rb"[1-9][0-9]{0,9}",got):
                        pid=int(got)
                        break
                    require(got==b"" and process.poll() is None,"candidate exited without observed complete catalogue lock wait")
                    if time.monotonic()>=deadline: break
                    time.sleep(.025)
                require(pid is not None and pid!=held_pid,"actual complete candidate catalogue lock wait not observed")
                if case=="late-cancel":
                    temporary=signal.with_suffix(".ready")
                    write_private(temporary,b"1")
                    os.rename(temporary,signal)
                    until=time.monotonic()+3
                    for _ in range(150):
                        if ack.exists() or ack.is_symlink():
                            info=ack.lstat()
                            require(stat.S_ISREG(info.st_mode) and info.st_mode&0o077==0 and info.st_size in (0,1),
                                    "wrong exact late-cancel acknowledgement")
                            if info.st_size==1:
                                require(sha_file(ack,1)==sha(b"1"),"wrong late-cancel acknowledgement content")
                                break
                        require(process.poll() is None,"late-cancel candidate exited before acknowledgement")
                        if time.monotonic()>=until: raise AssertionError("late-cancel acknowledgement absent")
                        time.sleep(.02)
                    else:
                        raise AssertionError("late-cancel acknowledgement absent")
                    held_stack.close()
                elif case=="transport":
                    require(self.psql("SELECT pg_catalog.pg_terminate_backend(pid,5000) FROM ("+blocked.rstrip(";")+
                                      ") a WHERE pid="+str(pid)+";")==b"t",
                            "observed exact candidate owner transport not terminated")
                    held_stack.close()
                else:
                    # Deadline while the actual source-bound catalogue
                    # query still waits. Only after exact native refusal release the
                    # independent lock so PG can retire its closed socket.
                    require(process.wait(timeout=10)==0,"actual blocked deadline did not refuse")
                    held_stack.close()
                yield {"actual_owner_catalogue_lock_wait":True,"exact_blocker_pid_bound":True,
                       "catalogue_query_sha256":CATALOG_SQL_SHA,"catalogue_query_bytes":CATALOG_SQL_BYTES,
                       "waiting_lock_mode":"AccessShareLock","held_lock_mode":"AccessExclusiveLock",
                       "lock_relation":"store_meta"}

    def identity_control(self):
        self.wait_retired()
        old=self.log()
        observer=("SELECT pid FROM pg_catalog.pg_stat_activity WHERE usename='fang_store_owner' "
                  "AND datname='fang_store_ci' AND query='SELECT pg_catalog.pg_sleep(120);' "
                  "AND wait_event_type='Timeout' AND wait_event='PgSleep';")
        with self.held_session(OWNER,"SELECT pg_catalog.pg_sleep(120);",observer):
            with self.candidate_process("identity"):
                pass
        self.wait_retired()
        current=self.log()
        require(current.startswith(old) and self.census()==self.baseline,
                "identity refusal changed exact data or retained resource")
        self.events.append({"case":"residual-owner","native":"identity","actual_residual_owner":True,
                           "log_sha256":sha(current[len(old):])})
        self.positive("restored-residual-owner")

    def cleanup(self):
        if not self.created:
            return
        # Refuse the wrong container; never delete by a broad name/label
        # query. If the start failed before its exact CID, only a bounded
        # CID file from this newly created root can identify the container.
        if self.cid is None and (self.root/"pg.cid").is_file() and not (self.root/"pg.cid").is_symlink():
            path=self.root/"pg.cid"
            sha_file(path,65)
            fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            with os.fdopen(fd,"rb") as f:
                raw=f.read(66)
            if re.fullmatch(rb"[0-9a-f]{64}\n?",raw): self.cid=raw.strip().decode("ascii")
        if self.cid is not None:
            c=one_json(["docker","inspect",self.cid])
            require(c["Id"]==self.cid and c["Name"]=="/"+NAME and c["Image"]==self.image_id
                    and c["Config"]["Labels"].get("org.fang.session-store-a1.run")==self.run,
                    "refuse cleanup of unknown disposable container")
            exact(["docker","rm","-f","-v",self.cid],timeout=60)
            code,out,err=run(["docker","container","ls","-a","--filter","id="+self.cid,"--format","{{.ID}}"])
            require(code==0 and out==b"" and err==b"","exact disposable container not removed")
        require(shutil.rmtree.avoids_symlink_attacks and self.root.is_dir() and not self.root.is_symlink()
                and self.root.stat().st_mode&0o077==0,"wrong private disposable cleanup root")
        shutil.rmtree(self.root)
        require(not self.root.exists() and not self.root.is_symlink(),"private synthetic fixture inputs not removed")

def hosted(mode,publication,output,labels):
    # The caller binds publication receipt to exact candidate source/head,
    # graph/native checks and selected provider before invoking this.
    fixture=Fixture(mode,publication)
    require(set(labels)=={"fang_head","fang_base","github_run_id","github_run_attempt","tree"}
            and all(re.fullmatch(r"[a-f0-9]{40}",labels[x]) for x in ("fang_head","fang_base","tree"))
            and fixture.run==labels["github_run_id"]+":"+labels["github_run_attempt"],
            "wrong exact A1 PG source/run association")
    try:
        fixture.start()
        fixture.controls()
        require(fixture.census()==fixture.baseline,"final data/retirement changed")
        result={**labels,"schema":1,"provider":mode,"run":fixture.run,"image":IMAGE,
                "image_id":fixture.image_id,"consumer_sha256":fixture.exe_digest,
                "schema_sha256":SCHEMA_SHA,"exact_fixture_data_sha256":fixture.baseline,
                "exact_expression_roster_sha256":fixture.expression_digest,
                "events":fixture.events}
    finally:
        fixture.cleanup()
    result["container_removed_exactly"]=True
    groups=(*CATALOG_CASES,"extra-column","missing-column","pgXtempYoutside","pgXtoastYtempZoutside",
            "wrong-installation","cancel","bad-tls","wrong-role","wrong-db","marker-drift","marker-missing",
            "owner-bad-secret","service-bad-secret","bad-ca","no-tls","trust-auth")
    expected=["initial"]
    for case in groups:
        expected.extend((case,"restored-"+case))
    for leaf in ("empty","overflow","public","fifo","symlink"):
        expected.extend(("owner-"+leaf,"service-"+leaf))
    expected.extend(("restored-credentials","held-lock","restored-held-lock"))
    for case in ("late-cancel","deadline","transport","residual-owner"):
        expected.extend((case,"restored-"+case))
    expected.append("final")
    require(len(expected)==135==len(set(expected)) and [x["case"] for x in result["events"]]==expected,
            "wrong exact ordered actual disposable control roster")
    raw=json.dumps(result,sort_keys=True,separators=(",",":")).encode()
    require(len(raw)<=512*1024,"oversized sanitized PG receipt")
    write_private(output,raw+b"\n")
