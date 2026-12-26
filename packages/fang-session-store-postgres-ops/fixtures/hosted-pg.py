"""Hosted-only A2 disposable PostgreSQL identity, observation and controls.

No operator database, service credentials, user-selected host/command, raw
SQL outputs or database logs. This fixture requires exact released PG17.6
container, exact source-published executable and independent prior proof
receipts. All credentials/data are generated solely for this CI attempt.
"""
import contextlib
import hashlib
import hmac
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
NAME="fang-session-store-a2-pg"
ADMIN="fang_store_a2_admin"
OWNER="fang_store_a2_owner"
LOOKUP="fang_store_a2_lookup"
REVOKE="fang_store_a2_revoke"
SERVICE=LOOKUP
OUTSIDE="fang_store_a2_outside"
DB="fang_store_a2_ci"
NS="fang_session_store_a2"
KEY=5062413524388757809
MAX_LOG=16*1024*1024
CATALOG_SOURCE_SHA="1666f5987253f6ef6faff9d027e0c297b40d169c48526a542d5fe11fc546d480"
CATALOG_SQL_SHA="115a335590a9793e977c14cfd76fb66d1b05b1577261bf60b6f4227f887a4c32"
CATALOG_SQL_BYTES=19223
ACTIVITY_QUERY_SIZE=32768
LOCAL_APP="fang-a2-ci-sql"
RETIRE_SQL=("SELECT pg_catalog.pg_backend_pid(), count(*) FROM pg_catalog.pg_stat_activity "
            "WHERE datname='fang_store_a2_ci' AND usename IN ('fang_store_a2_owner','fang_store_a2_lookup','fang_store_a2_revoke');")
# PG17.6 backend_startup.c:203-215, common/ip.c:236-245,
# auth.c:654-668, postinit.c:253-299, postgres.c:5216-5221.
# Only complete Docker timestamped, UTC, LOG records for the exact local
# administrator observer are allowed in pre-admission refusal evidence.
LOCAL_LOG=re.compile(rb"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,9})?Z "
    rb"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}\.[0-9]{3} UTC "
    rb"\[([1-9][0-9]{0,9})\] user=([^ ]*) db=([^ ]*) app=([^ ]*) LOG:  (.*)$")
LOCAL_DISCONNECT=re.compile(rb"disconnection: session time: [0-9]+:[0-9]{2}:[0-9]{2}\.[0-9]{3} user=fang_store_a2_admin database=fang_store_a2_ci host=\[local\]")
MAPPING={"5432/tcp":[{"HostIp":"127.0.0.1","HostPort":"15435"}]}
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
    "revoke-inherit",
    "revoke-member",
    "revoke-member-reverse",
    "lookup-revoke-role-membership",
    "lookup-session-update",
    "lookup-epoch-revision",
    "revoke-extra-column",
    "revoke-retained-count",
    "revoke-insert-delete",
    "revoke-temp-create",
    "wrong-grantor",
    "schema-owner",
    "relation-owner",
    "inheritance",
)
SCHEMA_SHA="f609da4bb58b9cadc7d3d7eee610bd05b7ad15163d41121bc52a3400e209fd16"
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
HBA="""local all fang_store_a2_admin,fang_store_a2_owner trust
local all all reject
hostssl fang_store_a2_ci fang_store_a2_lookup,fang_store_a2_revoke 0.0.0.0/0 scram-sha-256
hostssl fang_store_a2_ci fang_store_a2_lookup,fang_store_a2_revoke ::/0 scram-sha-256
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

class FixtureCommandRefusal(AssertionError):
    """Fixed sanitized command failure; never retain raw argv or streams."""
    def __init__(self,argv,code,out,err):
        super().__init__("fixed disposable fixture command refused")
        self.diagnostic=command_diagnostic(argv,code,out,err)


def command_diagnostic(argv,code,out,err):
    # Fixed executable/action vocabulary only; never export argv, SQL,
    # credentials, paths, or raw diagnostic text. The command exit and
    # finite source-grounded markers are explanatory, never acceptance.
    role="other-fixed"
    if argv and argv[0]=="docker":
        if len(argv)>=3 and argv[1:3]==["image","inspect"]: role="docker-image-inspect"
        elif len(argv)>=3 and argv[1:3]==["container","ls"]: role="docker-container-list"
        elif len(argv)>=2 and argv[1] in ("pull","run","inspect","logs","rm"): role="docker-"+argv[1]
        elif len(argv)>=2 and argv[1]=="exec":
            if "psql" in argv: role="docker-local-psql"
            elif "pg_isready" in argv: role="docker-readiness"
            else: role="docker-exec-fixed"
    elif argv and argv[0]=="openssl" and len(argv)>=2 and argv[1] in ("req","x509","verify"):
        role="openssl-"+argv[1]
    diagnostic=out.lower()+b"\n"+err.lower()
    exact_markers={
        "sql-syntax":(b"syntax error at or near",),
        "sql-permission":(b"permission denied",b"insufficient privilege"),
        "sql-owner":(b"must be owner",b"must be superuser"),
        "sql-constraint":(b"violates check constraint",b"violates foreign key constraint",b"duplicate key value"),
        "sql-relation":(b"relation ",b"does not exist"),
        "sql-role":(b"role ",b"does not exist"),
        "sql-column":(b"column ",b"does not exist"),
        "sql-function":(b"function ",b"does not exist"),
        "sql-already-exists":(b"already exists",),
        "sql-transaction":(b"current transaction is aborted",b"cannot run inside a transaction block"),
        "sql-no-grant":(b"no privileges were granted",b"no privileges could be revoked"),
        "sql-connection":(b"connection refused",b"server closed the connection",b"connection to server"),
        "sql-auth":(b"password authentication failed",b"pg_hba.conf rejects connection",b"no pg_hba.conf entry"),
        "docker-registry":(b"manifest unknown",b"pull access denied",b"toomanyrequests",b"rate limit"),
        "docker-daemon":(b"error response from daemon",b"cannot connect to the docker daemon"),
        "docker-missing":(b"no such container",b"no such image"),
        "docker-mount":(b"invalid mount config",b"bind source path does not exist"),
        "docker-network":(b"port is already allocated",b"failed to bind port",b"network is unreachable"),
        "tls-verify":(b"certificate verify failed",b"unable to get local issuer certificate",b"hostname mismatch"),
        "tls-input":(b"could not read",b"unable to load",b"error loading file"),
        "timeout":(b"timed out",b"deadline exceeded"),
    }
    categories=sorted(name for name,words in exact_markers.items() if
        (all(word in diagnostic for word in words) if name in ("sql-relation","sql-role","sql-column","sql-function")
         else any(word in diagnostic for word in words)))
    return {"role":role,"exit_code":code if type(code)is int and -256<=code<=256 else "other",
            "stdout_bytes":len(out),"stderr_bytes":len(err),
            "stdout_sha256":sha(out),"stderr_sha256":sha(err),
            "categories":categories or ["unclassified"]}


def exact(argv,data=None,timeout=30,limit=1024*1024):
    code,out,err=run(argv,data,timeout,limit)
    if code!=0:
        raise FixtureCommandRefusal(argv,code,out,err)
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
    require(os.environ.get("FANG_SESSION_STORE_A2_CI")=="yes","disposable fixture not authorized")
    require(os.environ.get("GITHUB_ACTIONS")=="true" and os.environ.get("RUNNER_OS")=="Linux",
            "hosted Linux CI identity missing")
    run_id,attempt=os.environ.get("GITHUB_RUN_ID",""),os.environ.get("GITHUB_RUN_ATTEMPT","")
    require(re.fullmatch(r"[1-9][0-9]{0,20}",run_id) and re.fullmatch(r"[1-9][0-9]{0,6}",attempt),
            "wrong exact hosted run identity")
    parent=Path(os.environ.get("RUNNER_TEMP","/nonexistent"))
    require(parent.is_absolute() and parent.is_dir() and not parent.is_symlink()
            and "," not in str(parent),"wrong runner private root")
    return parent/"fang-session-store-a2",run_id+":"+attempt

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
        self.exe=PACKAGE/"bazel-bin/session_operations_fixture"
        self.owner=self.root/"owner.password"
        self.lookup=self.root/"lookup.password"
        self.revoke=self.root/"revoke.password"
        self.catalogue_sql=self.source_sql("CATALOG",CATALOG_SQL_SHA,CATALOG_SQL_BYTES)
        self.sql={name:self.source_sql(name) for name in ("IDENTITY","LOCK","SETTINGS","MARKER","HINT","ACCOUNT","FINAL","FLOOR","REVOKE")}
        self.seed_rows=None
        self.ca=self.root/"ca.pem"
        self.config=self.root/"config/postgresql.conf"
        self.hba=self.root/"config/pg_hba.conf"
        self.exe_digest=sha_file(self.exe.resolve(strict=True),64*1024*1024)
        require(os.access(self.exe,os.X_OK) and self.exe_digest==receipt["consumer_sha256"],
                "unbound published A2 consumer")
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
        require(labels.get("org.fang.session-store-a2")=="true"
                and labels.get("org.fang.session-store-a2.run")==self.run,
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
        argv=["docker","exec","-i","-e","PGOPTIONS=-c client_min_messages=warning -c synchronous_commit=off","-e","PGAPPNAME="+LOCAL_APP,self.cid,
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
        expected=("\n".join(("local|all|fang_store_a2_admin,fang_store_a2_owner|trust","local|all|all|reject",
            want_type+"|fang_store_a2_ci|fang_store_a2_lookup,fang_store_a2_revoke|"+want_method,
            want_type+"|fang_store_a2_ci|fang_store_a2_lookup,fang_store_a2_revoke|"+want_method,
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
        passwords=tuple(secrets.token_hex(32) for _ in range(4))
        require(len(set(passwords))==4,"synthetic credentials collided")
        for path,value in zip((self.root/"admin.password",self.owner,self.lookup,self.revoke),passwords):
            write_private(path,value.encode())
        write_private(self.config,CONFIG.encode(),0o644)
        write_private(self.hba,HBA.encode(),0o644)
        # Stable private CA and distinct wrong CA; all cert generation is
        # hosted; only server leaf and key are mounted, not CA private key.
        for prefix,subject in (("ca","Fang disposable A2 CI CA"),("wrong-ca","Fang wrong A2 CI CA")):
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
              "--label","org.fang.session-store-a2=true","--label","org.fang.session-store-a2.run="+self.run,
              "--publish","127.0.0.1:15435:5432/tcp",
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
            "CREATE ROLE "+LOOKUP+" LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD '"+passwords[2]+"';\n"+
            "CREATE ROLE "+REVOKE+" LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS PASSWORD '"+passwords[3]+"';\n"+
            "CREATE ROLE "+OUTSIDE+" NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;\n"+
            "CREATE DATABASE "+DB+" OWNER "+OWNER+";\n")
        require(self.psql(setup,database="postgres")==b"","unexpected synthetic role/database output")
        del passwords,setup
        require(self.psql((PACKAGE/"fixtures/schema.sql").read_text(),role=OWNER)==b"",
                "unexpected exact fixture schema output")
        self.wait_retired()
        self.verify_settings()
        self.seed()
        self.verify_expressions()

    def log(self):
        out,err=exact(["docker","logs","--timestamps",self.cid],timeout=20,limit=MAX_LOG)
        require(len(out)+len(err)<=MAX_LOG,"oversized complete private PG log")
        return err


    def source_sql(self,name,wanted=None,size=None):
        require(name in ("IDENTITY","LOCK","SETTINGS","MARKER","CATALOG","HINT","ACCOUNT","FINAL","FLOOR","REVOKE"),
                "wrong selected production SQL identity")
        path=PACKAGE/"src/catalog.rt"
        require(sha_file(path,65536)==CATALOG_SOURCE_SHA,"wrong exact production query source")
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as f:
            data=f.read(65537)
        require(len(data)<=65536 and sha(data)==CATALOG_SOURCE_SHA,"changed exact production query source")
        found=re.findall(rb'^pub\(super\) const '+name.encode()+rb': &str = "([\s\S]*?)";\n',data,re.MULTILINE)
        require(len(found)==1 and 0<len(found[0])<ACTIVITY_QUERY_SIZE and b"\\" not in found[0],
                "wrong exact source-bound query")
        if wanted is not None:
            require(sha(found[0])==wanted and len(found[0])==size,"wrong exact pinned catalogue query")
        return found[0]

    def oracle(self,which):
        # Independent actual HMAC; input literals are synthetic public CI
        # only. Never return the raw bearer, log a digest or retain it.
        if which=="cli":
            return hmac.digest(b"\x6a"*32,b"fang-api-auth:legacy-cli:v1\0"+b"B"*32,"sha256").hex()
        require(which in ("primary","other-account","other-tenant","missing"),"wrong synthetic digest role")
        role={"primary":b"A","other-account":b"C","other-tenant":b"D","missing":b"Z"}[which]
        return hmac.digest(b"\x5a"*32,b"fang-api-auth:opaque:v1\0"+b"fat1_"+role*32,"sha256").hex()

    def seed(self,cli=False):
        self.wait_retired()
        now=int(time.time())
        require(1700000000<now<4102444800,"wrong disposable actual realtime")
        floor=now-60
        # Restore is only owner-controlled fixture setup while all role
        # backends have retired. Not a runtime maintenance or issuer API.
        if cli:
            entries=[(2,"cli",1,1)]
        else:
            entries=[(1,"primary",1,1),(1,"other-account",1,2),(1,"other-tenant",2,3)]
        rows=",".join("("+str(profile)+",1,pg_catalog.decode('"+self.oracle(which)+"','hex'),"+
            str(tenant)+","+str(account)+","+str(now-30)+","+str(now+3600)+",3630,0,false)"
            for profile,which,tenant,account in entries)
        count=1 if cli else 3
        scope_rows=f"(1,1,0,0,{floor},1)"
        if not cli:
            scope_rows+=f",(1,2,0,0,{floor},1),(2,3,0,0,{floor},1)"
        sql=("SET log_statement TO none;\nBEGIN;\nDELETE FROM "+NS+".session_digest;\nDELETE FROM "+NS+".account_scope;\n"+
             f"INSERT INTO {NS}.account_scope VALUES {scope_rows};\nINSERT INTO {NS}.session_digest VALUES {rows};\n"+
             f"UPDATE {NS}.store_meta SET installation_id=71,total_retained={count},active_profile={2 if cli else 1},active_key_id=1,config_generation={12 if cli else 11};\nCOMMIT;\n")
        # SET log_statement is superuser-controlled. Use fixture admin,
        # not the native service or operator owner credential.
        require(self.psql(sql,ADMIN)==b"","synthetic independent digest seed refused")
        self.wait_retired()
        data=self.state()
        require(data["meta"]==[[1,2,71,count,2 if cli else 1,1,12 if cli else 11]]
                and data["accounts"]==([ [1,1,0,0,floor,1] ] if cli else
                    [[1,1,0,0,floor,1],[1,2,0,0,floor,1],[2,3,0,0,floor,1]])
                and len(data["sessions"])==count,"wrong actual synthetic seed roster")
        for profile,which,tenant,account in entries:
            require([profile,1,self.oracle(which),tenant,account,now-30,now+3600,3630,0,False] in data["sessions"],
                    "wrong independent typed digest seed")
        return data

    def state(self):
        # Private independent full ledger/floor/session projection; row
        # payload and digest never enter evidence. No candidate read here.
        raw=self.psql(f"""SELECT pg_catalog.json_build_object(
 'meta',(SELECT COALESCE(pg_catalog.json_agg(pg_catalog.json_build_array(singleton,schema_version,installation_id,total_retained,active_profile,active_key_id,config_generation) ORDER BY singleton),'[]'::json) FROM {NS}.store_meta),
 'accounts',(SELECT COALESCE(pg_catalog.json_agg(pg_catalog.json_build_array(tenant_id,account_id,credential_epoch,verifier_revision,clock_floor_seconds,retained_count) ORDER BY tenant_id,account_id),'[]'::json) FROM {NS}.account_scope),
 'sessions',(SELECT COALESCE(pg_catalog.json_agg(pg_catalog.json_build_array(session_profile,key_id,pg_catalog.encode(token_digest,'hex'),tenant_id,account_id,issued_at_seconds,expires_at_seconds,issued_limit_seconds,credential_epoch,revoked) ORDER BY session_profile,key_id,token_digest),'[]'::json) FROM {NS}.session_digest));""",ADMIN)
        result=json.loads(raw,object_pairs_hook=unique_object)
        require(set(result)=={"meta","accounts","sessions"} and len(result["meta"])<=1
                and len(result["accounts"])<=3 and len(result["sessions"])<=3,"wrong bounded actual state roster")
        require(all(len(r)==7 and all(type(x)is int for x in r) for r in result["meta"])
                and all(len(r)==6 and all(type(x)is int for x in r) for r in result["accounts"])
                and all(len(r)==10 and all(type(r[x])is int for x in (0,1,3,4,5,6,7,8))
                        and type(r[9])is bool and re.fullmatch(r"[a-f0-9]{64}",r[2]) for r in result["sessions"]),
                "wrong private state shape")
        return result

    def state_hash(self,state):
        return sha(json.dumps(state,sort_keys=True,separators=(",",":")).encode())

    def assert_change(self,before,after,scope=None,window=None,revoke=None):
        # Fully compare every private row/field. Only an explicitly
        # matched account's floor and self-revoked row may change.
        expected=json.loads(json.dumps(before))
        if scope is not None:
            require(window is not None,"missing independent realtime window")
            matches=[r for r in after["accounts"] if r[:2]==list(scope)]
            old=[r for r in expected["accounts"] if r[:2]==list(scope)]
            require(len(matches)==len(old)==1 and window[0]<=matches[0][4]<=window[1]
                    and matches[0][4]>=old[0][4],"wrong actual scoped durable floor")
            old[0][4]=matches[0][4]
        if revoke is not None:
            matched=[r for r in expected["sessions"] if r[2]==self.oracle(revoke)]
            require(len(matched)==1 and matched[0][3:5]==list(scope),"wrong matched self-revoke row")
            matched[0][9]=True
        require(after==expected,"unexpected actual retained, cross-scope or session state change")
        return {"before_sha256":self.state_hash(before),"after_sha256":self.state_hash(after),
                "exact_unchanged_except_selected_floor_revoked":True,
                "floor_confirmed":scope is not None,"revoke_confirmed":revoke is not None}

    def verify_expressions(self):
        # Exact independent actual PG17.6 deparser output derived from
        # sealed A2 source. No whitespace normalization or loose fallback.
        actual=self.psql("SET search_path TO pg_catalog; SELECT c.conname||'|'||pg_catalog.pg_get_expr(c.conbin,c.conrelid) "
                         "FROM pg_catalog.pg_constraint c JOIN pg_catalog.pg_class t ON t.oid=c.conrelid "
                         "JOIN pg_catalog.pg_namespace n ON n.oid=t.relnamespace WHERE n.nspname='"+NS+"' "
                         "AND c.contype='c' ORDER BY c.conname;")
        expected_bytes=b"account_scope_account|(account_id > 0)\naccount_scope_epoch|(credential_epoch >= 0)\naccount_scope_floor|(clock_floor_seconds >= 0)\naccount_scope_retained|(retained_count >= 0)\naccount_scope_revision|(verifier_revision >= 0)\naccount_scope_tenant|(tenant_id > 0)\nsession_digest_account|(account_id > 0)\nsession_digest_epoch|(credential_epoch >= 0)\nsession_digest_expiry|(expires_at_seconds > issued_at_seconds)\nsession_digest_issued|(issued_at_seconds >= 0)\nsession_digest_key|(key_id > 0)\nsession_digest_limit|(issued_limit_seconds > 0)\nsession_digest_profile|((session_profile >= 1) AND (session_profile <= 2))\nsession_digest_tenant|(tenant_id > 0)\nsession_digest_width|(octet_length(token_digest) = 32)\nsession_digest_window|(((expires_at_seconds)::numeric - (issued_at_seconds)::numeric) <= (issued_limit_seconds)::numeric)\nstore_meta_generation|(config_generation > 0)\nstore_meta_installation|(installation_id > 0)\nstore_meta_key|(active_key_id > 0)\nstore_meta_profile|((active_profile >= 1) AND (active_profile <= 2))\nstore_meta_retained|(total_retained >= 0)\nstore_meta_singleton|(singleton = 1)\nstore_meta_version|(schema_version = 2)"
        require(len(expected_bytes.splitlines())==23,"wrong exact fixed expression roster")
        require(actual==expected_bytes,"actual exact A2 PG17.6 expressions differ")
        digest=sha(actual)
        require(not hasattr(self,"expression_digest") or self.expression_digest==digest,"restored actual expression mismatch")
        self.expression_digest=digest
        # Independently enumerate fixed actual grants. Compare full
        # grantee/grantor/privilege and cardinality, not effective auth.
        rows=self.psql("SELECT c.relname||'|'||a.attname||'|'||r.rolname||'|'||x.privilege_type||'|'||g.rolname||'|'||x.is_grantable::text "
              "FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class c ON c.oid=a.attrelid JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace "
              "CROSS JOIN LATERAL pg_catalog.aclexplode(a.attacl) x JOIN pg_catalog.pg_roles r ON r.oid=x.grantee JOIN pg_catalog.pg_roles g ON g.oid=x.grantor "
              "WHERE n.nspname='"+NS+"' ORDER BY 1;")
        exact_rows=[]
        for role in (LOOKUP,REVOKE):
            for table,columns in (
                ("store_meta",("singleton","schema_version","installation_id","active_profile","active_key_id","config_generation")),
                ("account_scope",("tenant_id","account_id","credential_epoch","verifier_revision","clock_floor_seconds")),
                ("session_digest",("session_profile","key_id","token_digest","tenant_id","account_id","issued_at_seconds","expires_at_seconds","issued_limit_seconds","credential_epoch","revoked"))):
                for col in columns:
                    exact_rows.append("|".join((table,col,role,"SELECT",OWNER,"false")))
            exact_rows.append("|".join(("account_scope","clock_floor_seconds",role,"UPDATE",OWNER,"false")))
        exact_rows.append("|".join(("session_digest","revoked",REVOKE,"UPDATE",OWNER,"false")))
        require(len(exact_rows)==45 and sorted(rows.decode().splitlines())==sorted(exact_rows),
                "wrong exact independent 45 column grant inventory")
        self.acl_digest=sha(rows)
        require(self.psql(f"""SELECT
 (SELECT count(*) FROM pg_catalog.pg_constraint c JOIN pg_catalog.pg_class t ON t.oid=c.conrelid JOIN pg_catalog.pg_namespace n ON n.oid=t.relnamespace WHERE n.nspname='{NS}'),
 (SELECT count(*) FROM pg_catalog.pg_index i JOIN pg_catalog.pg_class t ON t.oid=i.indrelid JOIN pg_catalog.pg_namespace n ON n.oid=t.relnamespace WHERE n.nspname='{NS}'),
 (SELECT count(*) FROM pg_catalog.pg_trigger tr JOIN pg_catalog.pg_class t ON t.oid=tr.tgrelid JOIN pg_catalog.pg_namespace n ON n.oid=t.relnamespace WHERE n.nspname='{NS}'),
 (SELECT count(*) FROM pg_catalog.pg_attribute a JOIN pg_catalog.pg_class t ON t.oid=a.attrelid JOIN pg_catalog.pg_namespace n ON n.oid=t.relnamespace WHERE n.nspname='{NS}' AND t.relkind='r' AND a.attnum>0 AND NOT a.attisdropped);""")==b"27|4|4|23",
               "wrong exact independent table/constraint/index/trigger shape")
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
            elif msg==b'connection authenticated: user="fang_store_a2_admin" method=trust (/ci-conf/pg_hba.conf:1)':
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
            data.replace(b'connection authenticated: user="fang_store_a2_admin"',b'connection authenticated: user="arbitrary_role"',1),
            data.replace(b"method=trust",b"method=scram-sha-256",1),
            data.replace(b" application_name="+LOCAL_APP.encode()+b"\n",b" application_name="+LOCAL_APP.encode()+b" SSL enabled (protocol=TLSv1.3, cipher=TEST, bits=256)\n",1),
            rows[0].replace(b"LOG:  connection received: host=[local]",b"FATAL:  could not accept SSL connection",1)+data,
            rows[0]+data,
            data.replace(b"connection authorized: user=fang_store_a2_admin",b"connection authorized: user=fang_store_a2_lookup",1),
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


    def phases(self,kind):
        initial=["IDENTITY","BEGIN","TX","PATH","RLS","SETTINGS","LOCK"]
        admitted=initial+["CATALOG","MARKER"]
        hint=admitted+["HINT"]
        full=hint+["ACCOUNT","FINAL"]
        exact={
            "allow":full+["FLOOR","FLOOR","COMMIT"],
            "deny":full+["FLOOR","FLOOR","COMMIT"],
            "revoke":full+["FLOOR","REVOKE","FLOOR","COMMIT"],
            "missing":hint+["ROLLBACK"],
            "final-missing":full+["ROLLBACK"],
            "floor-regression":full+["ROLLBACK"],
            "catalogue":initial+["CATALOG","ROLLBACK"],
            "marker":admitted+["ROLLBACK"],
            "maintenance":initial+["ROLLBACK"],
            "account-lock":hint+["ACCOUNT","ROLLBACK"],
            "late-cancel":full+["FLOOR","ROLLBACK"],
            # PG17.6 extended PARSE/analyze acquires UPDATE target
            # RowExclusiveLock before Execute logs log_statement. Both
            # exact terminated blocked paths have no FLOOR execute;
            # the full source-bound waiting query is separate evidence.
            "deadline":full,
            "transport":full,
        }
        require(kind in exact,"unknown exact expected operation path")
        return exact[kind]

    def log_roster(self,data,expectations):
        # Actual role/pid binding and complete ordered selected command
        # phases. Raw log stays private. SQL parameters are suppressed.
        # The multiline CATALOG first line is an observed phase only;
        # exact source bytes are independently hash-pinned. The actual
        # blocked SQL is fully bound via pg_stat_activity below.
        received={}; auth={}; entries={}
        fixed={name:sql for name,sql in self.sql.items()}
        fixed.update({"BEGIN":b"BEGIN","TX":b"SET TRANSACTION ISOLATION LEVEL READ COMMITTED, READ WRITE",
                      "PATH":b"SET LOCAL search_path TO pg_catalog","RLS":b"SET LOCAL row_security TO off",
                      "ROLLBACK":b"ROLLBACK","COMMIT":b"COMMIT","CATALOG":self.catalogue_sql.splitlines()[0]})
        require(len(set(fixed.values()))==len(fixed),"duplicate fixed command phase")
        for i,line in enumerate(data.splitlines()):
            match=LOCAL_LOG.fullmatch(line)
            if match is None:
                continue
            pid,role,db,app,msg=match.groups()
            if msg.startswith(b"connection received: host=") and msg!=b"connection received: host=[local]":
                require(pid not in received,"duplicate nonlocal connection receipt")
                received[pid]=i
            for known in (LOOKUP,REVOKE):
                raw=known.encode()
                if re.fullmatch(rb'connection authenticated: identity="'+raw+rb'" method=scram-sha-256 \(.*\)',msg):
                    require(pid not in auth,"duplicate selected SCRAM success")
                    auth[pid]=(raw,i)
            if role not in (LOOKUP.encode(),REVOKE.encode()) or db!=DB.encode():
                continue
            if pid not in entries:
                entries[pid]={"role":role,"authorized":[],"disconnect":[],"phases":[]}
            e=entries[pid]
            require(e["role"]==role,"unexpected selected connection role change")
            if re.fullmatch(rb"connection authorized: user="+role+rb" database="+DB.encode()+
                            rb"(?: application_name=[^ ]+)? SSL enabled \(protocol=TLSv1\.[23], cipher=[^,]+, bits=[0-9]+\)",msg):
                e["authorized"].append(i)
            elif re.fullmatch(rb"disconnection: session time: [^ ]+ user="+role+rb" database="+DB.encode()+rb" host=[^ ]+(?: port=[0-9]+)?",msg):
                e["disconnect"].append(i)
            elif msg.startswith((b"execute <unnamed>: ",b"statement: ")):
                statement=msg.split(b": ",1)[1]
                labels=[name for name,sql in fixed.items() if statement==sql]
                require(len(labels)==1,"unknown selected native SQL command")
                e["phases"].append((labels[0],i))
        require(len(expectations)==len(entries)==len(auth)==len(received)
                and set(entries)==set(auth)==set(received),"extra/missing actual nonlocal role connection")
        observed=[]
        for pid,e in entries.items():
            require(len(e["authorized"])==len(e["disconnect"])==1 and auth[pid][0]==e["role"],
                    "wrong exact TLS/SCRAM/retirement identity")
            sequence=[received[pid],auth[pid][1],e["authorized"][0],*(i for _,i in e["phases"]),e["disconnect"][0]]
            require(sequence==sorted(set(sequence)),"wrong ordered actual selected protocol phases")
            observed.append((e["role"].decode(),tuple(x for x,_ in e["phases"])))
        expected=[(role,tuple(self.phases(kind))) for role,kind in expectations]
        require(sorted(observed)==sorted(expected),"wrong complete actual operation command path")
        return {"actual_nonlocal_connections":len(received),"actual_distinct_authenticated_pids":len(auth),
                "tls_scram_exact":True,"retirement":True,"paths":[{"role":role,"commands":list(seq)} for role,seq in sorted(observed)],
                "log_sha256":sha(data)}

    def log_controls(self,data):
        # The real accepted single lookup segment is the control anchor.
        # Mutations exist only in this private evidence process.
        expect=[(LOOKUP,"allow")]
        accepted=self.log_roster(data,expect)
        lines=data.splitlines(keepends=True)
        def unique(predicate):
            found=[i for i,line in enumerate(lines) if (m:=LOCAL_LOG.fullmatch(line.rstrip(b"\n"))) is not None and predicate(m)]
            require(len(found)==1,"wrong exact actual command-log control anchor")
            return found[0]
        auth=unique(lambda m:m[5].startswith(b'connection authenticated: identity="'+LOOKUP.encode()+b'"'))
        received=unique(lambda m:m[5].startswith(b"connection received: host=") and m[5]!=b"connection received: host=[local]")
        disconnected=unique(lambda m:m[2]==LOOKUP.encode() and m[5].startswith(b"disconnection:"))
        commit=unique(lambda m:m[2]==LOOKUP.encode() and m[5] in (b"execute <unnamed>: COMMIT",b"statement: COMMIT"))
        begin=unique(lambda m:m[2]==LOOKUP.encode() and m[5] in (b"execute <unnamed>: BEGIN",b"statement: BEGIN"))
        ident=unique(lambda m:m[2]==LOOKUP.encode() and m[5] in (b"execute <unnamed>: "+self.sql["IDENTITY"],b"statement: "+self.sql["IDENTITY"]))
        floors=[i for i,line in enumerate(lines) if (m:=LOCAL_LOG.fullmatch(line.rstrip(b"\n"))) is not None
                and m[2]==LOOKUP.encode() and m[5] in (b"execute <unnamed>: "+self.sql["FLOOR"],b"statement: "+self.sql["FLOOR"])]
        require(len(floors)==2,"wrong exact actual two clock-floor commands")
        swapped=lines.copy(); swapped[ident],swapped[begin]=swapped[begin],swapped[ident]
        variants=(b"".join(lines[:auth]+lines[auth+1:]),b"".join(lines[:auth]+[lines[auth]]+lines[auth:]),
                  b"".join(lines[:received]+lines[received+1:]),b"".join(lines[:disconnected]+[lines[disconnected]]+lines[disconnected:]),
                  b"".join(swapped),b"".join(lines[:commit]+[lines[commit].replace(b": COMMIT",b": ROLLBACK",1)]+lines[commit+1:]),
                  b"".join(lines[:floors[0]]+[lines[floors[0]]]+lines[floors[0]:]),
                  b"".join(lines[:commit]+[lines[commit].replace(b": COMMIT",b": SELECT 42",1)]+lines[commit:]))
        require(len(variants)==len(set(variants))==8,"wrong finite actual operation log controls")
        for changed in variants:
            require(changed!=data,"no-op actual operation log control")
            try:
                self.log_roster(changed,expect)
            except AssertionError:
                pass
            else:
                raise AssertionError("corrupt actual operation log accepted")
        require(self.log_roster(data,expect)==accepted,"actual operation log changed after controls")
        return len(variants)

    def connection_refusal(self,data,case):
        # Bind every statement/execute by the exact received TCP PID,
        # regardless of reported account/database. A wrong role/database
        # can never disappear from the no-SQL predicate. Local admin
        # observer queries remain separately scoped to other PIDs.
        require(case in ("lookup-bad-tls","lookup-bad-role","lookup-bad-db","bad-secret","bad-ca","no-tls","trust-auth"),
                "wrong fixed network refusal category")
        record=re.compile(LOCAL_LOG.pattern.replace(rb" LOG:  ",rb" (LOG|FATAL|ERROR|DETAIL|WARNING|PANIC):  "))
        received=[]; sql_pids=set(); all_records={}
        for line in data.splitlines():
            match=record.fullmatch(line)
            if match is None: continue
            pid,role,db,app,severity,msg=match.groups()
            all_records.setdefault(pid,[]).append((severity,msg))
            if severity==b"LOG" and msg.startswith(b"connection received: host=") and msg!=b"connection received: host=[local]":
                host=re.fullmatch(rb"connection received: host=([0-9]{1,3}(?:[.][0-9]{1,3}){3}) port=([1-9][0-9]{0,4})",msg)
                require(host is not None and 1<=int(host[2])<=65535
                        and all(0<=int(x)<=255 for x in host[1].split(b".")),"wrong fixed IPv4 fixture connection receipt")
                received.append((pid,host[1]))
            if msg.startswith((b"execute ",b"statement: ")):
                sql_pids.add(pid)
        require(len(received)==1,"wrong exact nonlocal refused connection count")
        pid,host=received[0]
        require(pid not in sql_pids,"actual refused TCP backend performed SQL")
        seen=all_records[pid]
        auth=[msg for sev,msg in seen if sev==b"LOG" and msg.startswith(b"connection authenticated:")]
        authorized=[msg for sev,msg in seen if sev==b"LOG" and msg.startswith(b"connection authorized:")]
        fatal=[msg for sev,msg in seen if sev==b"FATAL"]
        # PG17.6 auth.c blob e0576f80, exact source renderers:
        # password failure lines288-294, explicit HBA rejection lines474-480,
        # trust authentication lines660-669. Bind actual attempted host,
        # selected wrong field, TLS transport and no post-startup SQL.
        if case=="bad-secret":
            require(not auth and not authorized and fatal==[b'password authentication failed for user "'+LOOKUP.encode()+b'"'],
                    "wrong exact actual password-auth refusal")
            witness="password-rejected"
        elif case in ("lookup-bad-role","lookup-bad-db"):
            role=b"fang_store_a2_missing" if case=="lookup-bad-role" else LOOKUP.encode()
            database=b"fang_store_a2_missing" if case=="lookup-bad-db" else DB.encode()
            expected=b'pg_hba.conf rejects connection for host "'+host+b'", user "'+role+b'", database "'+database+b'", SSL encryption'
            require(not auth and not authorized and fatal==[expected],"wrong exact actual role/database HBA rejection")
            witness="role-hba-rejected" if case=="lookup-bad-role" else "database-hba-rejected"
        elif case=="trust-auth":
            expected=b'connection authenticated: user="'+LOOKUP.encode()+b'" method=trust (/ci-conf/pg_hba.conf:3)'
            require(auth==[expected] and not any(b"method=scram-sha-256" in msg for msg in auth),
                    "wrong exact actual trust-auth startup witness")
            witness="actual-trust-startup-refused"
        else:
            require(not auth and not authorized,"actual transport refusal reached authenticated startup")
            witness={"lookup-bad-tls":"hostname-mismatch-before-auth","bad-ca":"wrong-ca-before-auth",
                     "no-tls":"ssl-disabled-before-auth"}[case]
        return {"actual_nonlocal_attempts":1,"all_attempted_pid_sql":0,
                "selected_sql":0,"auth_witness":witness,"actual_trust_auth_observed":case=="trust-auth",
                "log_sha256":sha(data)}

    def independent_transport_control(self,case):
        # Existing OpenSSL executable only, never raw credential material.
        # Verify the exact mounted server leaf against the generated
        # private CA and expected DNS name before testing wrong inputs.
        if case not in ("lookup-bad-tls","bad-ca","no-tls"):
            return {}
        leaf=self.root/"certs/server.crt"
        require(sha_file(leaf,65536) and sha_file(self.ca,65536),"missing fixed synthetic trust chain")
        good=["openssl","verify","-CAfile",str(self.ca),"-verify_hostname","localhost",str(leaf)]
        out,err=exact(good,timeout=10,limit=65536)
        require(out==str(leaf).encode()+b": OK\n" and err==b"","independent exact synthetic valid TLS certificate not verified")
        if case=="no-tls":
            require(self.psql("SHOW ssl;",database="postgres")==b"off","actual server SSL not disabled")
            return {"actual_ssl_disabled":True,"valid_private_chain_independently_verified":True}
        wrong=good.copy()
        if case=="lookup-bad-tls":
            wrong[wrong.index("localhost")]="wrong.invalid"
            expected=rb"error 62 at 0 depth lookup: hostname mismatch"
        else:
            wrong[wrong.index(str(self.ca))]=str(self.root/"wrong-ca.pem")
            expected=rb"error 20 at 0 depth lookup: unable to get local issuer certificate"
        code,out,err=run(wrong,timeout=10,limit=65536)
        require(code!=0 and len(re.findall(expected,err))==1,"wrong actual independent TLS negative verification")
        return {"valid_private_chain_independently_verified":True,"actual_independent_tls_refusal":case,
                "refusal_diagnostic_sha256":sha(err)}

    def argv(self,case,path=None,ca=None,extra=()):
        allowed=("lookup-api-allow","lookup-api-repeat","lookup-repeat-known-refusal","lookup-repeat-unknown-commit","lookup-race-first","lookup-api-other-account","lookup-api-other-tenant-authorized",
                 "lookup-cli-allow","lookup-api-deny","lookup-api-missing","lookup-api-other-tenant-refused","lookup-wrong-secret",
                 "lookup-cli-deny","lookup-catalogue","lookup-marker","lookup-marker-missing","lookup-wrong-generation","lookup-wrong-key-label",
                 "lookup-wrong-installation","lookup-lock","lookup-account-lock","lookup-floor-regression",
                 "lookup-pre-cancel","lookup-late-cancel","lookup-deadline","lookup-transport","lookup-unknown-commit",
                 "lookup-cross-profile","lookup-bad-tls","lookup-bad-secret","lookup-bad-role","lookup-bad-db",
                 "revoke-api","revoke-api-again","revoke-cli","revoke-missing","revoke-account-lock","revoke-maintenance-lock",
                 "revoke-catalogue","revoke-unknown-commit","credential-file")
        require(case in allowed,"unknown fixed native case")
        role=REVOKE if case.startswith("revoke-") else LOOKUP
        path=path or (self.lookup if role==LOOKUP else self.revoke)
        ca=ca or self.ca
        require(Path(path).is_relative_to(self.root) and Path(ca).is_relative_to(self.root)
                and all(Path(x).is_relative_to(self.root) for x in extra),"non-private fixture input")
        require(len(extra)==(2 if case in ("lookup-late-cancel","lookup-api-repeat","lookup-repeat-known-refusal","lookup-repeat-unknown-commit") else 0),"wrong fixed fixture signal roster")
        self.inspect()
        self.verify_consumer()
        return [str(self.exe),"--disposable-ci",str(path),str(ca),case,*map(str,extra)]

    def native(self,case,kind,scope=None,revoke=None,path=None,ca=None,label=None,check_state=True):
        self.wait_retired()
        transport=self.independent_transport_control(label or case) if kind=="network-refusal" else {}
        before=self.state() if check_state else None
        prior=self.log()
        admin_pids=self.wait_retired()
        old=self.log_after_observers(prior,admin_pids)
        lo=int(time.time())
        code,out,err=run(self.argv(case,path,ca),timeout=30)
        hi=int(time.time())
        require(code==0 and out==b"" and err==b"","actual native consumer refused expected case")
        observed=self.wait_retired()
        current=self.log_after_observers(old,observed)
        segment=current[len(old):]
        if kind=="preconnect":
            protocol=self.pre_admission_log(segment,observed)
            protocol["actual_log_corruption_controls"]=self.pre_admission_controls(segment,observed)
        elif kind=="network-refusal":
            protocol=self.connection_refusal(segment,label or case)
        else:
            protocol=self.log_roster(segment,[(REVOKE if case.startswith("revoke-") else LOOKUP,kind)])
            if label=="api-primary-allow":
                protocol["actual_command_log_corruption_controls"]=self.log_controls(segment)
        # Separate actual row state observation after candidate log boundary.
        change=self.assert_change(before,self.state(),scope,(lo,hi),revoke) if check_state else {}
        entry={"case":label or case,"native":case,**protocol,**transport,**change}
        self.events.append(entry)
        return entry

    @contextlib.contextmanager
    def changed(self,create,restore,role=OWNER,observe=None):
        require(self.psql(create,role)==b"","unexpected fixed fixture mutation output")
        try:
            if observe is not None:
                require(self.psql(observe)==b"t","actual fixture mutation not observed")
            self.wait_retired()
            yield
        finally:
            require(self.psql(restore,role)==b"","unexpected fixed fixture restore output")
            self.wait_retired()

    def positive(self,label):
        return self.native("lookup-api-allow","allow",(1,1),label=label)
    @contextlib.contextmanager
    def held_session(self,role,sql,observer):
        # Bound actual disposable local backend; independent observer uses
        # fixed PG catalog identity of the exact held operation. Cleanup
        # never terminates an unrelated or caller-selected process.
        require(role in (ADMIN,OWNER),"wrong held disposable role")
        argv=["docker","exec","-i","-e","PGOPTIONS=-c client_min_messages=warning -c synchronous_commit=off","-e","PGAPPNAME="+LOCAL_APP,self.cid,"psql","-X","-qAt","-h","/var/run/postgresql","-v","ON_ERROR_STOP=1","-U",role,"-d",DB]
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
        argv=self.argv(case,extra=extra)
        def capped():
            resource.setrlimit(resource.RLIMIT_FSIZE,(8192,8192))
        with tempfile.TemporaryFile() as out,tempfile.TemporaryFile() as err:
            with subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=out,stderr=err,preexec_fn=capped) as process:
                try:
                    yield process
                    require(process.wait(timeout=30)==0 and out.tell()==err.tell()==0,
                            "exact concurrent native consumer result refused")
                finally:
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=5)

    def await_pid(self,observer,process=None,timeout=5):
        until=time.monotonic()+timeout
        for _ in range(250):
            got=self.psql(observer,timeout=3)
            if re.fullmatch(rb"[1-9][0-9]{0,9}",got):
                return int(got)
            require(got==b"" and (process is None or process.poll() is None),
                    "wrong exact real backend observer state")
            if time.monotonic()>=until: break
            time.sleep(.02)
        raise AssertionError("exact real backend observer condition absent")

    def wait_ack(self,ack,process):
        until=time.monotonic()+5
        for _ in range(250):
            if ack.exists() or ack.is_symlink():
                info=ack.lstat()
                require(stat.S_ISREG(info.st_mode) and info.st_mode&0o077==0 and info.st_size in (0,1),"wrong exact private ack")
                if info.st_size==1:
                    require(sha_file(ack,1)==sha(b"1") and process.poll() is None,"wrong live native ack")
                    return
            require(process.poll() is None,"candidate exited before independent ack")
            if time.monotonic()>=until: break
            time.sleep(.02)
        raise AssertionError("missing exact private native acknowledgement")

    def signal_once(self,signal):
        # Atomic complete private byte publication: the native watcher
        # must never see the zero-length creation window.
        require(signal.is_relative_to(self.root) and not signal.exists() and not signal.is_symlink(),
                "unexpected existing native release signal")
        temporary=signal.with_name(signal.name+".ready")
        write_private(temporary,b"1")
        os.rename(temporary,signal)
        require(sha_file(signal,1)==sha(b"1"),"wrong exact published native release signal")

    def interval_start(self):
        before=self.log()
        pids=self.wait_retired()
        return self.log_after_observers(before,pids)

    def interval_end(self,old):
        pids=self.wait_retired()
        new=self.log_after_observers(old,pids)
        return new[len(old):]

    def lock_holder(self,mode):
        require(mode in ("ShareLock","ExclusiveLock"),"wrong exact blocker mode")
        return (f"SELECT a.pid FROM pg_catalog.pg_stat_activity a JOIN pg_catalog.pg_locks l ON a.pid=l.pid "
                f"WHERE a.usename='{OWNER}' AND a.datname='{DB}' AND a.backend_type='client backend' "
                f"AND l.locktype='relation' AND l.relation='{NS}.account_scope'::regclass "
                f"AND l.mode='{mode}' AND l.granted "
                f"AND a.query='SELECT pg_catalog.pg_sleep(120);' AND a.wait_event='PgSleep';")

    def blocked_on(self,holder,role,which,mode,granted=None):
        require(type(holder)is int and 0<holder<=2147483647 and role in (LOOKUP,REVOKE)
                and which in ("FLOOR","ACCOUNT") and mode in ("RowExclusiveLock","RowShareLock"),
                "wrong selected exact wait identity")
        query=self.sql[which].decode().replace("'","''")
        suffix=""
        if granted is not None:
            require(granted=="RowShareLock","wrong exact prior account lock witness")
            suffix=(f" AND EXISTS(SELECT 1 FROM pg_catalog.pg_locks p WHERE p.pid=a.pid AND "
                    f"p.locktype='relation' AND p.relation=l.relation AND p.granted AND p.mode='{granted}')")
        return (f"SELECT a.pid FROM pg_catalog.pg_stat_activity a JOIN pg_catalog.pg_locks l ON l.pid=a.pid "
            f"WHERE a.usename='{role}' AND a.datname='{DB}' AND a.backend_type='client backend' "
            f"AND a.query='{query}' AND a.wait_event_type='Lock' "
            f"AND l.locktype='relation' AND l.relation='{NS}.account_scope'::regclass AND l.mode='{mode}' AND NOT l.granted "
            f"AND pg_catalog.pg_blocking_pids(a.pid)=ARRAY[{holder}]::integer[]"+suffix+";")

    def maintenance_holder(self):
        high=KEY>>32; low=KEY&0xffffffff
        observer=(f"SELECT a.pid FROM pg_catalog.pg_stat_activity a JOIN pg_catalog.pg_locks l ON l.pid=a.pid "
                  f"WHERE a.usename='{OWNER}' AND a.datname='{DB}' AND a.query='SELECT pg_catalog.pg_sleep(120);' "
                  f"AND a.wait_event='PgSleep' AND l.locktype='advisory' AND l.mode='ExclusiveLock' AND l.granted "
                  f"AND l.classid={high}::oid AND l.objid={low}::oid AND l.objsubid=1;")
        sql=f"SELECT pg_catalog.pg_advisory_lock({KEY}); SELECT pg_catalog.pg_sleep(120);\n"
        return self.held_session(OWNER,sql,observer)

    def repeat_same_authority(self,case):
        require(case in ("lookup-api-repeat","lookup-repeat-known-refusal","lookup-repeat-unknown-commit"),
                "wrong same-authority explicit next-call case")
        self.seed()
        before=self.state(); old=self.interval_start(); lo=int(time.time())
        first_kind="maintenance" if case=="lookup-repeat-known-refusal" else "allow"
        with tempfile.TemporaryDirectory(prefix="same-authority-",dir=self.root) as raw:
            root=Path(raw); signal=root/"release"; ack=root/"first"
            with contextlib.ExitStack() as stack:
                if case=="lookup-repeat-known-refusal":
                    stack.enter_context(self.maintenance_holder())
                elif case=="lookup-repeat-unknown-commit":
                    self.synchronous_mode(True)
                    stack.callback(self.synchronous_mode,False)
                with self.candidate_process(case,(signal,ack)) as proc:
                    if case=="lookup-repeat-unknown-commit":
                        observer=(f"SELECT pid FROM pg_catalog.pg_stat_activity WHERE datname='{DB}' AND usename='{LOOKUP}' "
                                  "AND backend_type='client backend' AND query='COMMIT' AND wait_event_type='IPC' AND wait_event='SyncRep';")
                        pid=self.await_pid(observer,proc,timeout=8)
                        require(self.psql(observer)==str(pid).encode() and self.psql("SELECT count(*) FROM pg_catalog.pg_stat_replication;",
                                database="postgres")==b"0","detached same-object uncertain COMMIT")
                        # xact.c 4cecf630, lines1533–1536: marked clog,
                        # still in ProcArray; do not require visible rows yet.
                        require(self.psql("SELECT pg_catalog.pg_terminate_backend(pid,5000) FROM ("+observer.rstrip(";")+
                                          ") a WHERE pid="+str(pid)+";")==b"t","same-object actual uncertain COMMIT not terminated")
                    self.wait_ack(ack,proc)
                    # First actual result is already consumed by the
                    # same live process; release only fixture-owned
                    # blocker/config before the independent witness.
                    stack.close()
                    retired_pids=self.wait_retired()
                    require(proc.poll() is None and self.psql(
                        f"SELECT count(*) FROM pg_catalog.pg_locks l JOIN pg_catalog.pg_stat_activity a ON a.pid=l.pid "
                        f"WHERE a.datname='{DB}' AND a.usename IN ('{LOOKUP}','{REVOKE}');")==b"0",
                        "same live capacity-one authority did not retire before explicit next call")
                    mid=self.log_after_observers(old,retired_pids)
                    require(mid.startswith(old),"wrong first retirement log boundary")
                    first=self.log_roster(mid[len(old):],[(LOOKUP,first_kind)])
                    if first_kind=="maintenance":
                        self.assert_change(before,self.state())
                    else:
                        self.assert_change(before,self.state(),(1,1),(lo,int(time.time())))
                    self.signal_once(signal)
                hi=int(time.time())
        protocol=self.log_roster(self.interval_end(old),[(LOOKUP,first_kind),(LOOKUP,"allow")])
        self.events.append({"case":case,"first_receipt":first,
             "same_live_process_between_calls":True,"actual_zero_roles_and_locks_before_second":True,
             "explicit_next_call_not_retry":True,"actual_first_commit_ack_unknown":case=="lookup-repeat-unknown-commit",**protocol,
             **self.assert_change(before,self.state(),(1,1),(lo,hi))})

    def maintenance_lock(self):
        self.seed()
        before=self.state(); old=self.interval_start()
        with self.maintenance_holder():
            for case in ("lookup-lock","revoke-maintenance-lock"):
                code,out,err=run(self.argv(case),timeout=15)
                require(code==0 and out==err==b"","actual maintenance exclusion refused expected result")
            require(self.state()==before,"actual blocked maintenance operation changed state")
        self.events.append({"case":"exclusive-maintenance","actual_same_key_exclusive":True,
             **self.log_roster(self.interval_end(old),[(LOOKUP,"maintenance"),(REVOKE,"maintenance")]),
             **self.assert_change(before,self.state())})
        self.positive("restored-exclusive-maintenance")

    def account_race(self,first_revoke=False):
        self.seed()
        before=self.state(); old=self.interval_start(); lo=int(time.time())
        first_role=REVOKE if first_revoke else LOOKUP
        first_case="revoke-api" if first_revoke else "lookup-race-first"
        second_role=LOOKUP if first_revoke else REVOKE
        second_case="lookup-account-lock" if first_revoke else "revoke-account-lock"
        with contextlib.ExitStack() as stack:
            holder=stack.enter_context(self.held_session(OWNER,"BEGIN; LOCK TABLE "+NS+".account_scope IN SHARE MODE; SELECT pg_catalog.pg_sleep(120);\n",self.lock_holder("ShareLock")))
            with self.candidate_process(first_case) as process:
                exact_wait=self.blocked_on(holder,first_role,"FLOOR","RowExclusiveLock","RowShareLock")
                pid=self.await_pid(exact_wait,process)
                require(pid!=holder,"detached first real account-lock owner")
                code,out,err=run(self.argv(second_case),timeout=15)
                require(code==0 and out==err==b"","actual second same-account NOWAIT operation refused wrong outcome")
                require(self.psql(exact_wait)==str(pid).encode() and process.poll() is None
                        and self.psql(f"SELECT count(*) FROM pg_catalog.pg_stat_activity WHERE usename='{second_role}' AND datname='{DB}';")==b"0",
                        "second refusal not bound to first live locked account or failed to retire")
                require(self.state()==before,"real blocked first/second operation prematurely changed state")
                # Release only the exact independently observed local
                # blocker, after the second request already refused.
                stack.close()
            hi=int(time.time())
        after=self.state()
        self.events.append({"case":"race-revoke-first" if first_revoke else "race-lookup-first",
            "first_actual_account_row_lock":True,"actual_first_floor_wait":True,
            "actual_second_nowait_refused_and_retired":True,"exact_independent_blocker":True,
            "floor_query_sha256":sha(self.sql["FLOOR"]),
            **self.log_roster(self.interval_end(old),[(first_role,"revoke" if first_revoke else "allow"),(second_role,"account-lock")]),
            **self.assert_change(before,after,(1,1),(lo,hi),"primary" if first_revoke else None)})
        if not first_revoke:
            self.native("revoke-api","revoke",(1,1),"primary",label="fresh-revoke-after-lookup-race")
        self.native("lookup-api-deny","deny",(1,1),label="lookup-denies-after-"+("revoke-first" if first_revoke else "lookup-first"))

    def interrupted_floor(self,case):
        require(case in ("lookup-late-cancel","lookup-deadline","lookup-transport"),"wrong exact late operation case")
        self.seed()
        before=self.state(); old=self.interval_start()
        with tempfile.TemporaryDirectory(prefix="late-operation-",dir=self.root) as raw:
            signal=Path(raw)/"signal"; ack=Path(raw)/"ack"
            extra=(signal,ack) if case=="lookup-late-cancel" else ()
            with contextlib.ExitStack() as stack:
                holder=stack.enter_context(self.held_session(OWNER,"BEGIN; LOCK TABLE "+NS+".account_scope IN SHARE MODE; SELECT pg_catalog.pg_sleep(120);\n",self.lock_holder("ShareLock")))
                with self.candidate_process(case,extra) as process:
                    observer=self.blocked_on(holder,LOOKUP,"FLOOR","RowExclusiveLock","RowShareLock")
                    pid=self.await_pid(observer,process,timeout=3 if case=="lookup-deadline" else 5)
                    require(pid!=holder,"detached interrupted candidate")
                    if case=="lookup-late-cancel":
                        self.signal_once(signal)
                        self.wait_ack(ack,process)
                        require(self.psql(observer)==str(pid).encode(),"late-cancel ack detached from real wait")
                        stack.close()
                    elif case=="lookup-transport":
                        require(self.psql("SELECT pg_catalog.pg_terminate_backend(pid,5000) FROM ("+observer.rstrip(";")+
                                          ") a WHERE pid="+str(pid)+";")==b"t","exact actual blocked candidate not terminated")
                        stack.close()
                    else:
                        require(process.wait(timeout=10)==0,"actual bounded deadline did not refuse")
                        # Keep independent blocker held. Parse/analyze
                        # still owns the blocked candidate; terminate
                        # only the exact previously witnessed PID before
                        # it can reach Execute. If already retired, prove
                        # no selected service backend remains instead.
                        current=self.psql(observer)
                        if current==str(pid).encode():
                            require(self.psql("SELECT pg_catalog.pg_terminate_backend(pid,5000) FROM ("+observer.rstrip(";")+
                                              ") a WHERE pid="+str(pid)+";")==b"t","exact deadline backend not terminated while blocked")
                        else:
                            require(current==b"" and self.psql(f"SELECT count(*) FROM pg_catalog.pg_stat_activity WHERE usename='{LOOKUP}' AND datname='{DB}';")==b"0",
                                    "deadline candidate changed or failed to retire before blocker release")
                        stack.close()
        self.events.append({"case":case,"actual_exact_floor_wait":True,"exact_independent_blocker":True,
            "source_query_sha256":sha(self.sql["FLOOR"]),"no_issued_success":True,
            **self.log_roster(self.interval_end(old),[(LOOKUP,case.removeprefix("lookup-"))]),
            **self.assert_change(before,self.state())})
        self.positive("restored-"+case)

    def synchronous_mode(self,enable):
        self.wait_retired()
        if enable:
            require(self.psql("ALTER SYSTEM SET synchronous_standby_names TO 'fang_ci_absent_standby';",database="postgres")==b"",
                    "wrong independent disposable SyncRep setup")
        else:
            require(self.psql("ALTER SYSTEM RESET synchronous_standby_names;",database="postgres")==b"",
                    "wrong independent disposable SyncRep restoration")
        require(self.psql("SELECT pg_catalog.pg_reload_conf();",database="postgres")==b"t","actual SyncRep reload refused")
        expected=b"fang_ci_absent_standby" if enable else b""
        until=time.monotonic()+5
        for _ in range(250):
            if self.psql("SHOW synchronous_standby_names;",database="postgres")==expected:
                require(self.psql("SELECT count(*) FROM pg_catalog.pg_stat_replication;",database="postgres")==b"0"
                        and self.psql("SHOW synchronous_commit;",database="postgres")==b"off",
                        "wrong actual absent standby or observer-only commit mode")
                return
            if time.monotonic()>=until: break
            time.sleep(.02)
        raise AssertionError("actual disposable SyncRep setting not observed")

    def unknown_commit(self,revoke=False):
        self.seed()
        before=self.state(); lo=int(time.time())
        role=REVOKE if revoke else LOOKUP
        case="revoke-unknown-commit" if revoke else "lookup-unknown-commit"
        # PG17.6 syncrep.c pinned e6df5281, waiting SyncRep is after
        # local commit. Never fabricate a reply or proxy a transaction.
        self.synchronous_mode(True)
        try:
            old=self.interval_start()
            with self.candidate_process(case) as process:
                observer=(f"SELECT pid FROM pg_catalog.pg_stat_activity WHERE datname='{DB}' AND usename='{role}' "
                          "AND backend_type='client backend' AND query='COMMIT' AND wait_event_type='IPC' AND wait_event='SyncRep';")
                pid=self.await_pid(observer,process,timeout=8)
                require(self.psql("SELECT count(*) FROM pg_catalog.pg_stat_replication;",database="postgres")==b"0",
                        "actual unknown commit standby unexpectedly exists")
                # xact.c 4cecf630 lines1533–1536 explicitly says CLOG is
                # committed while still running in ProcArray with locks.
                # Verify actual durable rows only after backend retirement.
                require(process.poll() is None and self.psql(observer)==str(pid).encode(),"detached observed COMMIT wait")
                require(self.psql("SELECT pg_catalog.pg_terminate_backend(pid,5000) FROM ("+observer.rstrip(";")+
                                  ") a WHERE pid="+str(pid)+";")==b"t","exact SyncRep candidate not terminated")
            hi=int(time.time())
            protocol=self.log_roster(self.interval_end(old),[(role,"revoke" if revoke else "allow")])
            after=self.state()
            self.events.append({"case":case,"actual_commit_sync_rep_wait":True,"absent_standby":True,
                "durable_local_commit_observed_after_retirement":True,"actual_native_refusal":True,
                "no_replay_or_compensation":True,**protocol,
                **self.assert_change(before,after,(1,1),(lo,hi),"primary" if revoke else None)})
        finally:
            self.synchronous_mode(False)
        self.native("lookup-api-deny" if revoke else "lookup-api-allow","deny" if revoke else "allow",(1,1),
                    label="restored-"+case)

    @contextlib.contextmanager
    def open_hint_blocker(self):
        # Source-grounded PG17.6 EXCLUSIVE (not ACCESS EXCLUSIVE):
        # AccessShare catalogue predecessor stays runnable; RowShare
        # ACCOUNT is blocked after the actual HINT. Keep the synthetic
        # owner psql transaction open, and allow exactly one sealed move.
        argv=["docker","exec","-i","-e","PGOPTIONS=-c client_min_messages=warning -c synchronous_commit=off",
              "-e","PGAPPNAME="+LOCAL_APP,self.cid,"psql","-X","-qAt","-h","/var/run/postgresql",
              "-v","ON_ERROR_STOP=1","-U",OWNER,"-d",DB]
        phrase="LOCK TABLE "+NS+".account_scope IN EXCLUSIVE MODE;"
        observer=(f"SELECT a.pid FROM pg_catalog.pg_stat_activity a JOIN pg_catalog.pg_locks l ON a.pid=l.pid "
                  f"WHERE a.usename='{OWNER}' AND a.datname='{DB}' AND a.application_name='{LOCAL_APP}' "
                  f"AND a.query='{phrase}' AND a.state='idle in transaction' AND l.locktype='relation' "
                  f"AND l.relation='{NS}.account_scope'::regclass AND l.mode='ExclusiveLock' AND l.granted;")
        def capped():
            resource.setrlimit(resource.RLIMIT_FSIZE,(8192,8192))
        with tempfile.TemporaryFile() as out,tempfile.TemporaryFile() as err:
            with subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=out,stderr=err,preexec_fn=capped) as proc:
                pid=None; completed=False
                try:
                    proc.stdin.write(("BEGIN;\n"+phrase+"\n").encode())
                    proc.stdin.flush()
                    pid=self.await_pid(observer,proc)
                    def move():
                        nonlocal completed
                        require(not completed and proc.poll() is None and self.psql(observer)==str(pid).encode(),
                                "wrong exact live stale-hint fixture owner")
                        # Synthetic adversarial out-of-band write ONLY.
                        # Move exactly the primary row, balance retained
                        # counts and commit before the blocked candidate
                        # obtains its now-stale account lock.
                        cmd=(f"UPDATE {NS}.session_digest SET account_id=2 WHERE tenant_id=1 AND account_id=1;\n"
                             f"UPDATE {NS}.account_scope SET retained_count=CASE account_id WHEN 1 THEN 0 ELSE 2 END "
                             "WHERE tenant_id=1 AND account_id IN (1,2);\nCOMMIT;\n")
                        proc.stdin.write(cmd.encode())
                        proc.stdin.close()
                        require(proc.wait(timeout=10)==0 and out.tell()==err.tell()==0,"exact synthetic stale-hint move refused")
                        completed=True
                    yield pid,move
                    require(completed,"missing exact synthetic stale-hint move")
                finally:
                    if proc.poll() is None:
                        if pid is not None and self.psql(observer)==str(pid).encode():
                            require(self.psql("SELECT pg_catalog.pg_terminate_backend(pid,5000) FROM ("+observer.rstrip(";")+
                                              ") a WHERE pid="+str(pid)+";")==b"t","own stale-hint blocker not terminated")
                        else:
                            proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill(); proc.wait(timeout=5)

    def stale_hint(self):
        self.seed()
        before=self.state(); old=self.interval_start()
        with self.open_hint_blocker() as (holder,move):
            with self.candidate_process("lookup-api-deny") as proc:
                observer=self.blocked_on(holder,LOOKUP,"ACCOUNT","RowShareLock")
                pid=self.await_pid(observer,proc)
                require(pid!=holder and self.psql(observer)==str(pid).encode() and self.state()==before,
                        "actual stale-hint prerequisite not witnessed")
                move()
        expected=json.loads(json.dumps(before))
        for account in expected["accounts"]:
            if account[:2]==[1,1]: account[5]=0
            elif account[:2]==[1,2]: account[5]=2
        moved=[r for r in expected["sessions"] if r[2]==self.oracle("primary")]
        require(len(moved)==1 and moved[0][3:5]==[1,1],"wrong synthetic moved row")
        moved[0][4]=2
        after=self.state()
        require(after==expected,"stale HINT refusal changed anything beyond exact synthetic owner move")
        self.events.append({"case":"stale-hint-final-reread","adversarial_disposable_owner_move":True,
            "actual_account_wait_after_hint":True,"account_query_sha256":sha(self.sql["ACCOUNT"]),
            "actual_final_reread_refused":True,"no_floor_or_revocation_change":True,
            "before_sha256":self.state_hash(before),"after_sha256":self.state_hash(after),
            **self.log_roster(self.interval_end(old),[(LOOKUP,"final-missing")])})
        self.seed()
        self.positive("restored-stale-hint")

    def distinct_scopes(self):
        self.seed()
        before=self.state(); old=self.interval_start(); lo=int(time.time())
        # Row-lock account (1,1) by an independent trusted observer
        # without an account table lock conflicting with other rows.
        observer=(f"SELECT a.pid FROM pg_catalog.pg_stat_activity a JOIN pg_catalog.pg_locks l ON a.pid=l.pid "
                  f"WHERE a.usename='{OWNER}' AND a.datname='{DB}' AND a.query='SELECT pg_catalog.pg_sleep(120);' "
                  f"AND a.wait_event='PgSleep' AND l.locktype='relation' AND l.relation='{NS}.account_scope'::regclass "
                  "AND l.mode='RowShareLock' AND l.granted;")
        sql=f"BEGIN; SELECT tenant_id FROM {NS}.account_scope WHERE tenant_id=1 AND account_id=1 FOR UPDATE; SELECT pg_catalog.pg_sleep(120);\n"
        with self.held_session(OWNER,sql,observer):
            for case in ("lookup-api-other-account","lookup-api-other-tenant-authorized"):
                code,out,err=run(self.argv(case),timeout=15)
                require(code==0 and out==err==b"","independent other account/tenant lookup refused")
            hi=int(time.time())
        after=self.state()
        expected=json.loads(json.dumps(before))
        for scope in ((1,2),(2,3)):
            row=[r for r in after["accounts"] if r[:2]==list(scope)]
            oldrow=[r for r in expected["accounts"] if r[:2]==list(scope)]
            require(len(row)==len(oldrow)==1 and lo<=row[0][4]<=hi and row[0][4]>=oldrow[0][4],
                    "wrong distinct scope actual floor")
            oldrow[0][4]=row[0][4]
        require(after==expected,"unrelated locked account/tenant or count changed")
        self.events.append({"case":"other-account-and-tenant-under-held-primary","actual_independent_primary_row_lock":True,
            "both_other_scopes_committed":True,"primary_unchanged":True,"before_sha256":self.state_hash(before),
            "after_sha256":self.state_hash(after),**self.log_roster(self.interval_end(old),[(LOOKUP,"allow"),(LOOKUP,"allow")])})

    def recreate_schema(self):
        require(self.psql("BEGIN; DROP TABLE "+NS+".session_digest; DROP TABLE "+NS+".account_scope; "
                          "DROP TABLE "+NS+".store_meta; DROP SCHEMA "+NS+"; COMMIT;",OWNER)==b"",
                "exact disposable schema recreation cleanup refused")
        require(sha_file(PACKAGE/"fixtures/schema.sql",65536)==SCHEMA_SHA,"changed sealed recreation source")
        require(self.psql((PACKAGE/"fixtures/schema.sql").read_text(),OWNER)==b"",
                "exact disposable schema recreation refused")
        self.seed()
        self.verify_expressions()

    def catalogue_controls(self):
        self.seed()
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
            ("public-connect","GRANT CONNECT ON DATABASE fang_store_a2_ci TO PUBLIC;","REVOKE CONNECT ON DATABASE fang_store_a2_ci FROM PUBLIC;",OWNER,
             "SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_database d,LATERAL pg_catalog.aclexplode(d.datacl) a WHERE d.datname='fang_store_a2_ci' AND a.grantee=0 AND a.privilege_type='CONNECT');"),
            ("outsider-connect",f"GRANT CONNECT ON DATABASE fang_store_a2_ci TO {outside};",f"REVOKE CONNECT ON DATABASE fang_store_a2_ci FROM {outside};",OWNER,
             f"SELECT pg_catalog.has_database_privilege('{outside}','fang_store_a2_ci','CONNECT');"),
            ("service-temp",f"GRANT TEMPORARY ON DATABASE fang_store_a2_ci TO {service};",f"REVOKE TEMPORARY ON DATABASE fang_store_a2_ci FROM {service};",OWNER,
             f"SELECT pg_catalog.has_database_privilege('{service}','fang_store_a2_ci','TEMP');"),
            ("service-db-create",f"GRANT CREATE ON DATABASE fang_store_a2_ci TO {service};",f"REVOKE CREATE ON DATABASE fang_store_a2_ci FROM {service};",OWNER,
             f"SELECT pg_catalog.has_database_privilege('{service}','fang_store_a2_ci','CREATE');"),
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
            ("service-update",f"GRANT UPDATE ON {NS}.account_scope TO {service};",f"REVOKE UPDATE ON {NS}.account_scope FROM {service}; GRANT UPDATE(clock_floor_seconds) ON {NS}.account_scope TO {service};",OWNER,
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
             f"ALTER TABLE {NS}.store_meta ADD CONSTRAINT store_meta_version CHECK(schema_version=2);",OWNER,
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
            ("revoke-inherit",f"ALTER ROLE {REVOKE} INHERIT;",f"ALTER ROLE {REVOKE} NOINHERIT;",ADMIN,
             f"SELECT rolinherit FROM pg_catalog.pg_roles WHERE rolname='{REVOKE}';"),
            ("revoke-member",f"GRANT {outside} TO {REVOKE};",f"REVOKE {outside} FROM {REVOKE};",ADMIN,
             f"SELECT pg_catalog.pg_has_role('{REVOKE}','{outside}','MEMBER');"),
            ("revoke-member-reverse",f"GRANT {REVOKE} TO {outside};",f"REVOKE {REVOKE} FROM {outside};",ADMIN,
             f"SELECT pg_catalog.pg_has_role('{outside}','{REVOKE}','MEMBER');"),
            ("lookup-revoke-role-membership",f"GRANT {REVOKE} TO {LOOKUP};",f"REVOKE {REVOKE} FROM {LOOKUP};",ADMIN,
             f"SELECT pg_catalog.pg_has_role('{LOOKUP}','{REVOKE}','MEMBER');"),
            ("lookup-session-update",f"GRANT UPDATE(revoked) ON {NS}.session_digest TO {LOOKUP};",
             f"REVOKE UPDATE(revoked) ON {NS}.session_digest FROM {LOOKUP};",OWNER,
             f"SELECT pg_catalog.has_column_privilege('{LOOKUP}','{NS}.session_digest','revoked','UPDATE');"),
            ("lookup-epoch-revision",f"GRANT UPDATE(credential_epoch,verifier_revision) ON {NS}.account_scope TO {LOOKUP};",
             f"REVOKE UPDATE(credential_epoch,verifier_revision) ON {NS}.account_scope FROM {LOOKUP};",OWNER,
             f"SELECT pg_catalog.has_column_privilege('{LOOKUP}','{NS}.account_scope','credential_epoch','UPDATE') AND pg_catalog.has_column_privilege('{LOOKUP}','{NS}.account_scope','verifier_revision','UPDATE');"),
            ("revoke-extra-column",f"GRANT UPDATE(expires_at_seconds) ON {NS}.session_digest TO {REVOKE};",
             f"REVOKE UPDATE(expires_at_seconds) ON {NS}.session_digest FROM {REVOKE};",OWNER,
             f"SELECT pg_catalog.has_column_privilege('{REVOKE}','{NS}.session_digest','expires_at_seconds','UPDATE');"),
            ("revoke-retained-count",f"GRANT UPDATE(retained_count) ON {NS}.account_scope TO {REVOKE};",
             f"REVOKE UPDATE(retained_count) ON {NS}.account_scope FROM {REVOKE};",OWNER,
             f"SELECT pg_catalog.has_column_privilege('{REVOKE}','{NS}.account_scope','retained_count','UPDATE');"),
            ("revoke-insert-delete",f"GRANT INSERT,DELETE ON {NS}.session_digest TO {REVOKE};",
             f"REVOKE INSERT,DELETE ON {NS}.session_digest FROM {REVOKE};",OWNER,
             f"SELECT pg_catalog.has_table_privilege('{REVOKE}','{NS}.session_digest','INSERT') AND pg_catalog.has_table_privilege('{REVOKE}','{NS}.session_digest','DELETE');"),
            ("revoke-temp-create",f"GRANT TEMPORARY,CREATE ON DATABASE {DB} TO {REVOKE};",
             f"REVOKE TEMPORARY,CREATE ON DATABASE {DB} FROM {REVOKE};",OWNER,
             f"SELECT pg_catalog.has_database_privilege('{REVOKE}','{DB}','TEMP') AND pg_catalog.has_database_privilege('{REVOKE}','{DB}','CREATE');"),
            ("wrong-grantor",f"GRANT USAGE ON SCHEMA {NS} TO {outside}; GRANT SELECT(singleton) ON {NS}.store_meta TO {outside} WITH GRANT OPTION; SET LOCAL ROLE {outside}; GRANT SELECT(singleton) ON {NS}.store_meta TO {LOOKUP}; RESET ROLE;",
             f"SET LOCAL ROLE {outside}; REVOKE SELECT(singleton) ON {NS}.store_meta FROM {LOOKUP}; RESET ROLE; REVOKE SELECT(singleton) ON {NS}.store_meta FROM {outside}; REVOKE USAGE ON SCHEMA {NS} FROM {outside};",ADMIN,
             f"SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_attribute a CROSS JOIN LATERAL pg_catalog.aclexplode(a.attacl) x JOIN pg_catalog.pg_roles g ON g.oid=x.grantor JOIN pg_catalog.pg_roles r ON r.oid=x.grantee WHERE a.attrelid='{NS}.store_meta'::regclass AND a.attname='singleton' AND g.rolname='{outside}' AND r.rolname='{LOOKUP}');"),
            ("schema-owner",f"ALTER SCHEMA {NS} OWNER TO {outside};",f"ALTER SCHEMA {NS} OWNER TO {owner};",ADMIN,
             f"SELECT nspowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='{outside}') FROM pg_catalog.pg_namespace WHERE nspname='{NS}';"),
            ("relation-owner",f"ALTER TABLE {NS}.store_meta OWNER TO {outside};",f"ALTER TABLE {NS}.store_meta OWNER TO {owner};",ADMIN,
             f"SELECT relowner=(SELECT oid FROM pg_catalog.pg_roles WHERE rolname='{outside}') FROM pg_catalog.pg_class WHERE oid='{NS}.store_meta'::regclass;"),
            ("inheritance",f"CREATE TABLE {NS}.fixture_child() INHERITS ({NS}.account_scope);",f"DROP TABLE {NS}.fixture_child;",OWNER,
             f"SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_inherits WHERE inhparent='{NS}.account_scope'::regclass);"),

        )

        require(tuple(row[0] for row in cases)==CATALOG_CASES,"wrong exact finite A2 catalogue control roster")
        for name,create,restore,role,observe in cases:
            before=self.state()
            with self.changed("BEGIN; "+create+" COMMIT;","BEGIN; "+restore+" COMMIT;",role,observe):
                native_case="revoke-catalogue" if name.startswith("revoke-") else "lookup-catalogue"
                event=self.native(native_case,"catalogue",label=name,check_state=False)
                event["actual_mutation_observed"]=True
            require(self.state()==before,"catalogue refusal or restoration changed private state")
            event["exact_state_restored_sha256"]=self.state_hash(before)
            self.verify_expressions()
            self.positive("restored-"+name)
        # Added/dropped physical columns require exact disposable
        # schema recreation, not a purported in-place restoration.
        for label,sql,observe in (
            ("extra-column",f"ALTER TABLE {NS}.store_meta ADD COLUMN fixture_extra int4;",
             f"SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_attribute WHERE attrelid='{NS}.store_meta'::regclass AND attname='fixture_extra');"),
            ("missing-column",f"ALTER TABLE {NS}.account_scope DROP COLUMN credential_epoch;",
             f"SELECT EXISTS(SELECT 1 FROM pg_catalog.pg_attribute WHERE attrelid='{NS}.account_scope'::regclass AND attisdropped);")):
            require(self.psql(sql,OWNER)==b"" and self.psql(observe)==b"t","actual column drift not observed")
            try:
                event=self.native("lookup-catalogue","catalogue",label=label,check_state=False)
                event["actual_mutation_observed"]=True
            finally:
                self.recreate_schema()
            self.positive("restored-"+label)
        for name in ("pgXtempYoutside","pgXtoastYtempZoutside"):
            before=self.state()
            create=f'CREATE SCHEMA "{name}" AUTHORIZATION {OWNER}; GRANT USAGE ON SCHEMA "{name}" TO {LOOKUP};'
            restore=f'REVOKE USAGE ON SCHEMA "{name}" FROM {LOOKUP}; DROP SCHEMA "{name}";'
            observe=f"SELECT pg_catalog.has_schema_privilege('{LOOKUP}','{name}','USAGE');"
            with self.changed("BEGIN; "+create+" COMMIT;","BEGIN; "+restore+" COMMIT;",OWNER,observe):
                event=self.native("lookup-catalogue","catalogue",label=name)
                event["actual_mutation_observed"]=True
            require(self.psql(f"SELECT count(*) FROM pg_catalog.pg_namespace WHERE nspname='{name}';")==b"0"
                    and self.state()==before,"wrong actual outside schema restoration")
            self.positive("restored-"+name)

    def marker_and_network(self):
        self.seed()
        for case in ("lookup-wrong-installation","lookup-wrong-generation","lookup-wrong-key-label"):
            self.native(case,"marker")
            self.positive("restored-"+case)
        before=self.state()
        for label,create,restore,observe in (
            ("marker-drift",f"UPDATE {NS}.store_meta SET installation_id=72;",
             f"UPDATE {NS}.store_meta SET installation_id=71;",f"SELECT installation_id=72 FROM {NS}.store_meta;"),
            ("marker-missing",f"DELETE FROM {NS}.store_meta;",
             f"INSERT INTO {NS}.store_meta VALUES (1,2,71,3,1,1,11);",f"SELECT count(*)=0 FROM {NS}.store_meta;")):
            with self.changed(create,restore,OWNER,observe):
                self.native("lookup-marker-missing" if label=="marker-missing" else "lookup-marker","marker",label=label)
            require(self.state()==before,"wrong exact marker restoration")
            self.positive("restored-"+label)
            before=self.state()
        for case in ("lookup-pre-cancel","lookup-cross-profile"):
            self.native(case,"preconnect")
            self.positive("restored-"+case)
        for case in ("lookup-bad-tls","lookup-bad-role","lookup-bad-db"):
            self.native(case,"network-refusal")
            self.positive("restored-"+case)
        wrong=self.root/"wrong.password"
        write_private(wrong,secrets.token_hex(32).encode())
        for label,kw in (("bad-secret",{"path":wrong}),("bad-ca",{"ca":self.root/"wrong-ca.pem"})):
            self.native("lookup-bad-secret","network-refusal",label=label,**kw)
            self.positive("restored-"+label)
        for label,config,hba,ssl_on,trust in (
            ("no-tls",CONFIG.replace("ssl = on","ssl = off"),HBA.replace("hostssl","hostnossl"),False,False),
            ("trust-auth",CONFIG,HBA.replace("scram-sha-256","trust"),True,True)):
            replace_file(self.config,config.encode())
            replace_file(self.hba,hba.encode())
            try:
                self.reload(ssl_on,trust)
                self.native("lookup-bad-secret","network-refusal",label=label)
            finally:
                replace_file(self.config,CONFIG.encode())
                replace_file(self.hba,HBA.encode())
                self.reload(True,False)
            self.positive("restored-"+label)
        with tempfile.TemporaryDirectory(prefix="credential-controls-",dir=self.root) as raw:
            root=Path(raw)
            empty,over,public,fifo,link=(root/name for name in ("empty","overflow","public","fifo","symlink"))
            write_private(empty,b"")
            write_private(over,b"x"*1025)
            write_private(public,b"synthetic-only",0o644)
            os.mkfifo(fifo,0o600)
            os.symlink(self.lookup,link)
            for path in (empty,over,public,fifo,link):
                self.native("credential-file","preconnect",path=path,label="credential-"+path.name)
        self.positive("restored-credentials")

    @contextlib.contextmanager
    def endpoint_blocker(self):
        # Pre-admit the actual operation with a same-session interactive
        # SHARE blocker. Release via its existing local pipe, not a new
        # Docker/psql invocation at the critical one-second boundary.
        phrase="LOCK TABLE "+NS+".account_scope IN SHARE MODE;"
        observer=(f"SELECT a.pid FROM pg_catalog.pg_stat_activity a JOIN pg_catalog.pg_locks l ON a.pid=l.pid "
                  f"WHERE a.usename='{OWNER}' AND a.datname='{DB}' AND a.application_name='{LOCAL_APP}' "
                  f"AND a.query='{phrase}' AND a.state='idle in transaction' AND l.locktype='relation' "
                  f"AND l.relation='{NS}.account_scope'::regclass AND l.mode='ShareLock' AND l.granted;")
        argv=["docker","exec","-i","-e","PGOPTIONS=-c client_min_messages=warning -c synchronous_commit=off",
              "-e","PGAPPNAME="+LOCAL_APP,self.cid,"psql","-X","-qAt","-h","/var/run/postgresql",
              "-v","ON_ERROR_STOP=1","-U",OWNER,"-d",DB]
        def capped():
            resource.setrlimit(resource.RLIMIT_FSIZE,(8192,8192))
        with tempfile.TemporaryFile() as out,tempfile.TemporaryFile() as err:
            with subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=out,stderr=err,preexec_fn=capped) as proc:
                pid=None; completed=False
                try:
                    proc.stdin.write(("BEGIN;\n"+phrase+"\n").encode())
                    proc.stdin.flush()
                    pid=self.await_pid(observer,proc)
                    def release():
                        nonlocal completed
                        require(not completed and proc.poll() is None,"wrong live exact expiry-endpoint blocker")
                        proc.stdin.write(b"ROLLBACK;\n")
                        proc.stdin.close()
                        require(proc.wait(timeout=5)==0 and out.tell()==err.tell()==0,"exact expiry blocker release refused")
                        completed=True
                    yield pid,release
                    require(completed,"missing exact expiry blocker release")
                finally:
                    if proc.poll() is None:
                        if pid is not None and self.psql(observer)==str(pid).encode():
                            require(self.psql("SELECT pg_catalog.pg_terminate_backend(pid,5000) FROM ("+observer.rstrip(";")+
                                              ") a WHERE pid="+str(pid)+";")==b"t","own expiry blocker not terminated")
                        else:
                            proc.terminate()
                        try:
                            proc.wait(timeout=5)
                        except subprocess.TimeoutExpired:
                            proc.kill();proc.wait(timeout=5)

    def expiry_endpoint(self,endpoint):
        before=self.state(); old=self.interval_start(); lo=int(time.time())
        require(lo<endpoint and [r[6] for r in before["sessions"] if r[2]==self.oracle("primary")]==[endpoint],
                "actual fixed endpoint absent before pre-admission")
        with self.endpoint_blocker() as (holder,release):
            with self.candidate_process("lookup-api-deny") as proc:
                observer=self.blocked_on(holder,LOOKUP,"FLOOR","RowExclusiveLock","RowShareLock")
                pid=self.await_pid(observer,proc,timeout=4)
                require(pid!=holder and self.psql(observer)==str(pid).encode() and int(time.time())<endpoint,
                        "actual exact first floor wait missed pre-endpoint witness")
                until=time.monotonic()+8
                # No Docker invocation in the release timing window.
                while int(time.time())<endpoint:
                    require(time.monotonic()<until and proc.poll() is None,"actual bounded expiry endpoint wait exceeded")
                    time.sleep(.002)
                require(int(time.time())==endpoint,"actual one-second endpoint release missed")
                release()
            hi=int(time.time())
        after=self.state()
        require([r[4] for r in after["accounts"] if r[:2]==[1,1]]==[endpoint],
                "actual second floor did not sample exact expiry endpoint")
        self.events.append({"case":"deny-expiry-endpoint","native":"lookup-api-deny",
            "actual_pre_endpoint_first_floor_wait":True,"actual_floors_second_equals_expiry_endpoint":True,
            "actual_existing_blocker_released_at_endpoint":True,
            "floor_query_sha256":sha(self.sql["FLOOR"]),
            **self.log_roster(self.interval_end(old),[(LOOKUP,"deny")]),
            **self.assert_change(before,after,(1,1),(lo,hi))})

    def lifecycle(self):
        self.seed()
        self.native("lookup-api-allow","allow",(1,1),label="api-primary-allow")
        self.native("lookup-api-other-account","allow",(1,2))
        self.native("lookup-api-other-tenant-authorized","allow",(2,3))
        self.native("lookup-api-other-tenant-refused","missing")
        self.native("lookup-api-missing","missing")
        self.native("lookup-wrong-secret","missing")
        self.native("revoke-missing","missing")
        # Every scenario has exact, fresh synthetic seeded state; no
        # previous denial is counted as a later proof of the same cause.
        for kind in ("expired","expiry-endpoint","future-issued","revoked","old-epoch"):
            self.seed()
            now=int(time.time())
            if kind=="expired":
                sql=f"UPDATE {NS}.session_digest SET issued_at_seconds={now-60},expires_at_seconds={now-1},issued_limit_seconds=59 WHERE tenant_id=1 AND account_id=1;"
            elif kind=="expiry-endpoint":
                endpoint=now+6
                sql=f"UPDATE {NS}.session_digest SET issued_at_seconds={now-30},expires_at_seconds={endpoint},issued_limit_seconds=36 WHERE tenant_id=1 AND account_id=1;"
            elif kind=="future-issued":
                sql=f"UPDATE {NS}.session_digest SET issued_at_seconds={now+100},expires_at_seconds={now+200},issued_limit_seconds=100 WHERE tenant_id=1 AND account_id=1;"
            elif kind=="revoked":
                sql=f"UPDATE {NS}.session_digest SET revoked=true WHERE tenant_id=1 AND account_id=1;"
            else:
                sql=f"UPDATE {NS}.account_scope SET credential_epoch=1 WHERE tenant_id=1 AND account_id=1;"
            require(self.psql(sql,OWNER)==b"","synthetic eligibility variation refused")
            setup=self.state()
            primary=[r for r in setup["sessions"] if r[2]==self.oracle("primary")]
            account=[r for r in setup["accounts"] if r[:2]==[1,1]]
            require(len(primary)==len(account)==1,"wrong exact eligible row control anchor")
            row=primary[0]
            if kind=="expired": require(row[6]==now-1 and row[5]==now-60,"wrong actual expiry setup")
            elif kind=="expiry-endpoint":
                require(row[6]==endpoint,"wrong actual exact expiry endpoint setup")
            elif kind=="future-issued": require(row[5]==now+100,"wrong actual future issuance setup")
            elif kind=="revoked": require(row[9] is True,"wrong actual prior revocation setup")
            else: require(account[0][2]==1 and row[8]==0,"wrong actual epoch mismatch setup")
            if kind=="expiry-endpoint":
                self.expiry_endpoint(endpoint)
            else:
                self.native("lookup-api-deny","deny",(1,1),label="deny-"+kind)
            if kind!="future-issued":
                self.native("revoke-api","revoke",(1,1),"primary",label="self-revoke-"+kind)
        self.seed()
        self.native("revoke-api","revoke",(1,1),"primary",label="api-self-revoke")
        self.native("revoke-api-again","revoke",(1,1),"primary",label="api-self-revoke-again")
        self.native("lookup-api-deny","deny",(1,1),label="api-deny-after-revoke")
        self.seed()
        floor=int(time.time())+600
        require(self.psql(f"UPDATE {NS}.account_scope SET clock_floor_seconds={floor} WHERE tenant_id=1 AND account_id=1;",OWNER)==b""
                and self.state()["accounts"][0][4]==floor,"actual future floor setup refused")
        self.native("lookup-floor-regression","floor-regression")
        self.seed()
        self.positive("restored-floor")
        self.seed(cli=True)
        self.native("lookup-cli-allow","allow",(1,1))
        self.native("revoke-cli","revoke",(1,1),"cli")
        self.native("revoke-cli","revoke",(1,1),"cli",label="revoke-cli-again")
        self.native("lookup-cli-deny","deny",(1,1))
        self.seed()
        self.positive("restored-api-profile")
    def reload(self,ssl_on,trust):
        measure="SELECT (EXTRACT(epoch FROM pg_catalog.pg_conf_load_time())*1000000)::bigint;"
        prior=self.psql(measure,database="postgres")
        require(re.fullmatch(rb"[1-9][0-9]{14,18}",prior),"wrong actual prior config reload time")
        require(self.psql("SELECT pg_catalog.pg_reload_conf();",database="postgres")==b"t",
                "actual private PG reload refused")
        deadline=time.monotonic()+5
        for _ in range(100):
            value=self.psql("SHOW ssl;",database="postgres")
            loaded=self.psql(measure,database="postgres")
            require(re.fullmatch(rb"[1-9][0-9]{14,18}",loaded),"wrong actual config reload time")
            if value==(b"on" if ssl_on else b"off") and int(loaded)>int(prior):
                self.verify_settings(ssl_on,trust)
                return
            if time.monotonic()>=deadline: break
            time.sleep(.05)
        raise AssertionError("exact disposable PG TLS mode did not reload")

    def controls(self):
        self.catalogue_controls()
        self.marker_and_network()
        self.lifecycle()
        self.maintenance_lock()
        self.account_race()
        self.account_race(first_revoke=True)
        self.distinct_scopes()
        self.stale_hint()
        for case in ("lookup-late-cancel","lookup-deadline","lookup-transport"):
            self.interrupted_floor(case)
        self.unknown_commit()
        self.unknown_commit(revoke=True)
        for case in ("lookup-api-repeat","lookup-repeat-known-refusal","lookup-repeat-unknown-commit"):
            self.repeat_same_authority(case)
        self.seed()
        self.verify_expressions()
        self.positive("final")
        require(self.psql(f"SELECT count(*) FROM pg_catalog.pg_stat_activity WHERE usename IN ('{OWNER}','{LOOKUP}','{REVOKE}');")==b"0",
                "actual final service/owner backend remains")
        require(self.psql("SHOW synchronous_standby_names;",database="postgres")==b""
                and self.psql("SELECT count(*) FROM pg_catalog.pg_stat_replication;",database="postgres")==b"0",
                "actual final SyncRep configuration not restored")
        self.verify_settings()
        self.final_state=self.state_hash(self.state())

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
                    and c["Config"]["Labels"].get("org.fang.session-store-a2.run")==self.run,
                    "refuse cleanup of unknown disposable container")
            exact(["docker","rm","-f","-v",self.cid],timeout=60)
            code,out,err=run(["docker","container","ls","-a","--filter","id="+self.cid,"--format","{{.ID}}"])
            require(code==0 and out==b"" and err==b"","exact disposable container not removed")
        require(shutil.rmtree.avoids_symlink_attacks and self.root.is_dir() and not self.root.is_symlink()
                and self.root.stat().st_mode&0o077==0,"wrong private disposable cleanup root")
        shutil.rmtree(self.root)
        require(not self.root.exists() and not self.root.is_symlink(),"private synthetic fixture inputs not removed")


def fixture_failure(error):
    # Source labels and line numbers only from this exact fixture module.
    # No exception strings, raw traceback, local paths or objects escape.
    source=Path(__file__).resolve()
    frames=[]
    cursor=error.__traceback__
    while cursor is not None:
        frame=cursor.tb_frame
        if Path(frame.f_code.co_filename).resolve()==source:
            name=frame.f_code.co_name
            require(re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]{0,80}",name) is not None
                    and 1<=cursor.tb_lineno<=10000,"invalid fixed diagnostic source frame")
            frames.append({"function":name,"line":cursor.tb_lineno})
        cursor=cursor.tb_next
    require(0<len(frames)<=32,"invalid bounded fixture failure frames")
    if isinstance(error,FixtureCommandRefusal):
        kind="fixed-command"
        command=error.diagnostic
    else:
        kind=("assertion" if isinstance(error,AssertionError) else
              "timeout" if isinstance(error,subprocess.TimeoutExpired) else
              "os" if isinstance(error,OSError) else
              "encoding" if isinstance(error,UnicodeError) else
              "shape" if isinstance(error,(ValueError,TypeError,KeyError,IndexError)) else "other")
        command=None
    return {"kind":kind,"frames":frames,"command":command}


def write_fixture_failure(output,labels,mode,fixture,primary,cleanup):
    path=output.with_name("postgres-failure.json")
    require(path.parent.is_dir() and not path.parent.is_symlink() and
            not path.exists() and not path.is_symlink(),"wrong fresh fixture refusal receipt path")
    entries=[] if fixture is None else fixture.events
    names=[x.get("case") if isinstance(x,dict) else None for x in entries[:202]]
    prefix_valid=(len(entries)<=201 and all(isinstance(name,str) and
        re.fullmatch(r"[a-zA-Z0-9-]{1,100}",name) for name in names)
        and len(names)==len(set(names)))
    # An invalid partial event sequence is NOT accepted, and must not
    # prevent the original sanitized refusal from being retained.
    payload={**labels,"schema":1,"provider":mode,
             "completed_prefix_count":min(len(entries),202),"completed_prefix_shape_valid":prefix_valid,
             "completed_prefix_case_ids":names if prefix_valid else [],
             "primary":primary,"cleanup":cleanup}
    raw=(json.dumps(payload,sort_keys=True,indent=2)+"\n").encode()
    require(len(raw)<=32768,"oversized sanitized fixture refusal receipt")
    write_private(path,raw)


def hosted(mode,publication,output,labels):
    # Caller separately verifies actual native/conditional image
    # publication/ledger before ever selecting loopback fixture binary.
    require(set(labels)=={"fang_head","fang_base","github_run_id","github_run_attempt","tree"}
            and all(re.fullmatch(r"[a-f0-9]{40}",labels[x]) for x in ("fang_head","fang_base","tree")),
            "wrong exact A2 PG source/run association")
    fixture=None
    primary=None
    cleanup=None
    try:
        fixture=Fixture(mode,publication)
        require(fixture.run==labels["github_run_id"]+":"+labels["github_run_attempt"],
                "wrong exact A2 PG source/run association")
        fixture.start()
        fixture.controls()
        result={**labels,"schema":1,"provider":mode,"run":fixture.run,"image":IMAGE,
                "image_id":fixture.image_id,"consumer_sha256":fixture.exe_digest,
                "schema_sha256":SCHEMA_SHA,"catalogue_source_sha256":CATALOG_SOURCE_SHA,
                "catalogue_query_sha256":CATALOG_SQL_SHA,"catalogue_query_bytes":CATALOG_SQL_BYTES,
                "exact_expression_roster_sha256":fixture.expression_digest,"exact_acl_sha256":fixture.acl_digest,
                "final_private_state_sha256":fixture.final_state,
                "events":fixture.events}
    except Exception as error:
        primary=fixture_failure(error)
        raise
    finally:
        try:
            if fixture is not None:
                fixture.cleanup()
        except Exception as error:
            cleanup=fixture_failure(error)
            raise
        finally:
            # Preserve both original and cleanup failures if the latter
            # masks the former. Never turn either into a successful gate.
            if primary is not None or cleanup is not None:
                write_fixture_failure(output,labels,mode,fixture,primary,cleanup)
    result["container_removed_exactly"]=True
    groups=(*CATALOG_CASES,"extra-column","missing-column","pgXtempYoutside","pgXtoastYtempZoutside",
            "lookup-wrong-installation","lookup-wrong-generation","lookup-wrong-key-label",
            "marker-drift","marker-missing","lookup-pre-cancel","lookup-cross-profile","lookup-bad-tls",
            "lookup-bad-role","lookup-bad-db","bad-secret","bad-ca","no-tls","trust-auth")
    expected=["initial"]
    for case in groups:
        expected.extend((case,"restored-"+case))
    expected.extend(("credential-empty","credential-overflow","credential-public","credential-fifo","credential-symlink","restored-credentials",
                     "api-primary-allow","lookup-api-other-account","lookup-api-other-tenant-authorized","lookup-api-other-tenant-refused",
                     "lookup-api-missing","lookup-wrong-secret","revoke-missing"))
    for kind in ("expired","expiry-endpoint","future-issued","revoked","old-epoch"):
        expected.append("deny-"+kind)
        if kind!="future-issued": expected.append("self-revoke-"+kind)
    expected.extend(("api-self-revoke","api-self-revoke-again","api-deny-after-revoke","lookup-floor-regression","restored-floor",
                     "lookup-cli-allow","revoke-cli","revoke-cli-again","lookup-cli-deny","restored-api-profile",
                     "exclusive-maintenance","restored-exclusive-maintenance",
                     "race-lookup-first","fresh-revoke-after-lookup-race","lookup-denies-after-lookup-first",
                     "race-revoke-first","lookup-denies-after-revoke-first","other-account-and-tenant-under-held-primary",
                     "stale-hint-final-reread","restored-stale-hint"))
    for case in ("lookup-late-cancel","lookup-deadline","lookup-transport","lookup-unknown-commit","revoke-unknown-commit"):
        expected.extend((case,"restored-"+case))
    expected.extend(("lookup-api-repeat","lookup-repeat-known-refusal","lookup-repeat-unknown-commit","final"))
    require(len(expected)==len(set(expected))==len(result["events"])==201 and
            [x["case"] for x in result["events"]]==expected,"wrong exact ordered A2 actual control roster")
    result["actual_event_count"]=len(expected)
    raw=(json.dumps(result,sort_keys=True,indent=2)+"\n").encode()
    require(len(raw)<=4*1024*1024,"oversized sanitized actual A2 PG receipt")
    require(output.parent.is_dir() and not output.parent.is_symlink() and not output.exists(),
            "wrong exact fresh private sanitized output")
    write_private(output,raw)
