"""Source-bound negative compiler fixtures; unknown raw diagnostics fail closed.

Exact message families come from pinned typeck/message.rt
90e9ce4a8405b34bf60289f63882c72222b92dcb, resolve/error.rt
7c28a16d99e287ab5f3b18070221b6698ce865fc and borrowck/error.rt
e8220263439a321aebb042f3c5046f004950e1a3, not generic build failures.
"""
import re
from types import SimpleNamespace
TYPES={"raw_cli":("LegacyCliTokenDigest","LegacyCliToken"),"raw_api":("TokenDigest","ApiToken"),
       "cross_api":("TokenDigest","LegacyCliTokenDigest"),"cross_cli":("LegacyCliTokenDigest","TokenDigest"),
       "raw_bytes":("LegacyCliTokenDigest","[u8; 32]")}
TYPE_LINE={"raw_cli":6,"raw_api":6,"cross_api":6,"cross_cli":6,"raw_bytes":5}
PRIVATE={"forge_issue":("ProspectiveIssue",("selector","scope","plan")),
         "forge_observation":("StoredSessionObservation",("scope","profile","key_id","lifecycle"))}
BORROWS=("a borrowed value doesn't live long enough","a value is dropped while it is borrowed","a lifetime may not live long enough")
PLACE=re.compile(r" +--> (negative/[a-z_]+\.rt):([1-9][0-9]*):([1-9][0-9]*)")
BAR=re.compile(r" +\|")
EXCERPT=re.compile(r" *([1-9][0-9]*) \| (.*)")
CARET=re.compile(r" +\|( +)(\^+)")
COUNT=re.compile(r"found ([1-9][0-9]*) (error|errors)")
FORBIDDEN=re.compile(r"(?i)\b(?:panic\w*|crash\w*|fatal|killed|segfault|traceback|internal error|compiler bug|out of memory|unable|unexpected|not supported|warning|exception|timed? out)\b")

def require(ok,message):
    if not ok:
        raise AssertionError(message)

def type_name(value):
    return re.escape("&"+value) if value.startswith("[") else r"&(?:fang_api_auth::)?"+value

def kind(name,msg,line,col,width,source):
    if name in TYPES:
        expected,found=TYPES[name]
        require(re.fullmatch(r"expected `"+type_name(expected)+r"`, found `"+type_name(found)+r"`",msg),"wrong typed boundary diagnostic")
        require(line==TYPE_LINE[name] and source.strip().startswith("DigestSelector::"),"wrong typed boundary source")
        require(source.index("DigestSelector::")+1<=col<=source.index(", key_id")+1 and col+width-1<=len(source),"wrong typed boundary caret")
        return "mismatched-profile-or-token"
    if name in PRIVATE:
        typ,fields=PRIVATE[name]
        words=("a field here is private","this type has private fields, or may gain more",*("`"+f+"` is private" for f in fields))
        require(msg in words and line==6 and source.strip().startswith(typ+" {"),"wrong private boundary diagnostic")
        require(source.index(typ)+1<=col<=source.rindex("}")+1 and col+width-1<=source.rindex("}")+1,"wrong private boundary caret")
        return "private-observation-construction"
    require(name=="borrow_escape" and msg in BORROWS and line in (5,6,7,8),"wrong borrowed lifetime diagnostic")
    require("digest" in source or "DigestSelector" in source or source.strip()=="}","wrong borrowed lifetime source")
    return "borrowed-local-escape"

def validate(run,name,source):
    require(run.returncode==1,"wrong exact negative compiler status")
    text=run.stdout
    require(0<len(text.encode())<=65536 and "\r" not in text and "\x1b" not in text,"wrong negative compiler output bounds or encoding")
    lines,original=text.splitlines(),source.splitlines()
    out=[]; pos=0
    while pos<len(lines):
        msg=lines[pos]; count=COUNT.fullmatch(msg)
        if count:
            require(int(count[1])==len(out)>0 and count[2]==("error" if len(out)==1 else "errors")
                and not any(x.strip() for x in lines[pos+1:]),"wrong exact negative diagnostic footer")
            break
        require(msg.startswith("error: ") and not FORBIDDEN.search(msg) and pos+4<len(lines),"unclassified negative diagnostic")
        frame=[pattern.fullmatch(value) for pattern,value in zip((PLACE,BAR,EXCERPT,CARET),lines[pos+1:pos+5])]
        require(all(frame),"wrong negative diagnostic frame")
        path,row,col=frame[0].groups();row,col=int(row),int(col)
        require(path=="negative/"+name+".rt" and 1<=row<=len(original),"diagnostic outside planted source")
        excerpt,caret=frame[2],frame[3];width=len(caret[2])
        require(excerpt.groups()==(str(row),original[row-1]) and len(caret[1])==col
                and 1<=col<=len(original[row-1]) and 1<=width<=len(original[row-1])-col+1,"wrong exact negative source excerpt or caret")
        record={"kind":kind(name,msg.removeprefix("error: "),row,col,width,original[row-1]),"line":row,"column":col,"width":width}
        require(record not in out,"duplicate planted diagnostic")
        out.append(record);pos+=5
        # A nonempty note needs real hosted source review. No generic
        # diagnostic or fallback acceptance by failure alone.
        require(pos<len(lines) and not lines[pos].strip(),"unclassified negative diagnostic note")
        while pos<len(lines) and not lines[pos].strip():
            pos+=1
    else:
        raise AssertionError("missing exact negative footer")
    require((name in TYPES and len(out)==1) or (name in PRIVATE and 1<=len(out)<=len(PRIVATE[name][1]))
            or (name=="borrow_escape" and 1<=len(out)<=2),"wrong exact negative count")
    return out

def controls(run,name,source):
    text=run.stdout;lines=text.splitlines(keepends=True)
    loc=next(i for i,x in enumerate(lines) if PLACE.fullmatch(x.rstrip("\n")))
    error=next(i for i,x in enumerate(lines) if x.startswith("error: "))
    count=next(i for i,x in enumerate(lines) if COUNT.fullmatch(x.rstrip("\n")))
    def alt(i,line):
        return "".join(lines[:i]+[line+"\n"]+lines[i+1:])
    changes=(alt(error,"error: syntax failure"),alt(loc,lines[loc].rstrip("\n").replace("negative/","src/")),
      alt(loc+2,lines[loc+2].rstrip("\n")+"X"),alt(loc+3,lines[loc+3].rstrip("\n")+"X"),alt(count,"found 99 errors"),
      alt(count,"found nonsense errors"),text+"INFO: fatal unrelated\n","error: unrelated\n"+text,
      alt(loc,lines[loc].rstrip("\n").rsplit(":",1)[0]+":0"),text.replace("error: ","INFO: error: ",1))
    require(len(changes)==len(set(changes))==10,"duplicate actual negative corruption")
    for bad in changes:
        require(bad!=text,"negative parser no-op corruption")
        try:
            validate(SimpleNamespace(returncode=1,stdout=bad),name,source)
        except AssertionError:
            pass
        else:
            raise AssertionError("corrupt negative diagnostic accepted")
    for status in (0,2,-11):
        try:
            validate(SimpleNamespace(returncode=status,stdout=text),name,source)
        except AssertionError:
            pass
        else:
            raise AssertionError("wrong negative return code accepted")
    extra=0
    if name=="raw_bytes":
        # A coherent but incorrect frame naming the actual closing brace
        # on line 6 must not be mistaken for the planted call on line 5.
        require(source.splitlines()[5]=="}" and PLACE.fullmatch(lines[loc].rstrip("\n"))[2]=="5",
                "wrong exact raw-bytes control source anchor")
        bogus=lines.copy()
        bogus[loc]=re.sub(r":5:[1-9][0-9]*$",":6:1",lines[loc].rstrip("\n"))+"\n"
        bogus[loc+2]=" 6 | }\n"
        bogus[loc+3]="   | ^\n"
        try:
            validate(SimpleNamespace(returncode=1,stdout="".join(bogus)),name,source)
        except AssertionError as error:
            require(str(error)=="wrong typed boundary source","wrong raw-bytes brace control refusal")
        else:
            raise AssertionError("raw-bytes line-6 brace accepted as typed call")
        extra=1
    return len(changes)+3+extra

def repaired(name,source):
    if name in TYPES:
        want,have=TYPES[name]
        if name=="raw_bytes":
            return source.replace("use fang_session_store","use fang_api_auth::LegacyCliTokenDigest;\nuse fang_session_store",1).replace("[u8; 32]",want)
        return source.replace(have,want)
    if name=="forge_issue":
        return "#![dialect(Rust)]\nuse fang_session_store::ProspectiveIssue;\npub fn fixed<'a>(given: ProspectiveIssue<'a>) -> ProspectiveIssue<'a> { given }\n"
    if name=="forge_observation":
        return "#![dialect(Rust)]\nuse fang_session_store::StoredSessionObservation;\npub fn fixed(given: StoredSessionObservation) -> StoredSessionObservation { given }\n"
    require(name=="borrow_escape","unknown repair counterpart")
    return "#![dialect(Rust)]\nuse fang_api_auth::TokenDigest;\nuse fang_session_store::{DigestSelector, KeyId};\npub fn fixed<'a>(digest: &'a TokenDigest, key_id: KeyId) -> DigestSelector<'a> { DigestSelector::api(digest, key_id) }\n"
