"""Source-bound negative compiler fixtures; unknown raw diagnostics fail closed.

Exact message families come from pinned typeck/message.rt
90e9ce4a8405b34bf60289f63882c72222b92dcb, resolve/error.rt
7c28a16d99e287ab5f3b18070221b6698ce865fc and borrowck/error.rt
e8220263439a321aebb042f3c5046f004950e1a3, not generic build failures.
"""
import hashlib
import json
import re
from types import SimpleNamespace
TYPES={"raw_cli":("LegacyCliTokenDigest","LegacyCliToken"),"raw_api":("TokenDigest","ApiToken"),
       "cross_api":("TokenDigest","LegacyCliTokenDigest"),"cross_cli":("LegacyCliTokenDigest","TokenDigest"),
       "raw_bytes":("LegacyCliTokenDigest","[u8; 32]")}
TYPE_LINE={"raw_cli":6,"raw_api":6,"cross_api":6,"cross_cli":6,"raw_bytes":5}
PRIVATE={"forge_issue":("ProspectiveIssue",("selector","scope","plan")),
         "forge_observation":("StoredSessionObservation",("scope","profile","key_id","lifecycle"))}
# The pinned interface omits non-visible fields. In the actual forge_issue
# failure on both providers (run 51864022809), the compiler's first
# NoSuchField diagnostic exactly names ProspectiveIssue.selector. The
# observation fixture has the same source-grounded first inaccessible field;
# that second diagnostic has not yet been observed in a hosted run.
HIDDEN={
    "forge_issue":("ProspectiveIssue","selector",24,8,
                   "    ProspectiveIssue { selector, scope, plan }"),
    "forge_observation":("StoredSessionObservation","scope",32,5,
                         "    StoredSessionObservation { scope, profile, key_id, lifecycle }"),
}
HIDDEN_KIND="hidden-private-field-construction"
FORGE_ISSUE_DIAGNOSTIC_SHA256="00f0d79a9baf2cb37433919779d7a9f808107af282d43368486a51f4c8deb8f8"
# Independent reconstruction from the pinned renderer and both actual
# provider receipts, run 51881498117. No general note grammar is admitted.
BORROW_ESCAPE_SOURCE_SHA256="ebc77d1d60ab1d8bf85564fe749760b236ca92be0c44c9df0c5567fc67219def"
BORROW_ESCAPE_DIAGNOSTIC_SHA256="10495cc0822ca4e81eead274af3d3ff965e102669f77475cd11a9b700f86b0dc"
BORROW_ESCAPE_KIND="borrowed-local-escape"
BORROW_ESCAPE_MESSAGE="a value is dropped while it is borrowed"
NOTE_PLACE=re.compile(r"note: (the borrow is|the move is|the value is|in the macro call) at (negative/[a-z_]+\.rt):([1-9][0-9]*):([1-9][0-9]*)")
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

def hidden_message(name):
    typ,field,*_=HIDDEN[name]
    return f"`{typ}` has no visible field `{field}`"

def kind(name,msg,line,col,width,source):
    if name in TYPES:
        expected,found=TYPES[name]
        require(re.fullmatch(r"expected `"+type_name(expected)+r"`, found `"+type_name(found)+r"`",msg),"wrong typed boundary diagnostic")
        require(line==TYPE_LINE[name] and source.strip().startswith("DigestSelector::"),"wrong typed boundary source")
        require(source.index("DigestSelector::")+1<=col<=source.index(", key_id")+1 and col+width-1<=len(source),"wrong typed boundary caret")
        return "mismatched-profile-or-token"
    if name in PRIVATE:
        if msg==hidden_message(name):
            typ,field,want_col,want_width,want_source=HIDDEN[name]
            require(line==6 and col==want_col and width==want_width and source==want_source
                and source[col-1:col+width-1]==field,
                "wrong exact hidden-field source or caret")
            return HIDDEN_KIND
        typ,fields=PRIVATE[name]
        words=("a field here is private","this type has private fields, or may gain more",*("`"+f+"` is private" for f in fields))
        require(msg in words and line==6 and source.strip().startswith(typ+" {"),"wrong private boundary diagnostic")
        require(source.index(typ)+1<=col<=source.rindex("}")+1 and col+width-1<=source.rindex("}")+1,"wrong private boundary caret")
        return "private-observation-construction"
    require(name=="borrow_escape" and msg in BORROWS and line in (5,6,7,8),"wrong borrowed lifetime diagnostic")
    require("digest" in source or "DigestSelector" in source or source.strip()=="}","wrong borrowed lifetime source")
    return "borrowed-local-escape"

def borrow_expected(source):
    rows=source.splitlines()
    require(hashlib.sha256(source.encode()).hexdigest()==BORROW_ESCAPE_SOURCE_SHA256
            and len(rows)==8 and rows[7]=="}"
            and rows[6]=="    DigestSelector::api(&digest, key_id)"
            and rows[6][24:31]=="&digest","wrong exact borrow escape fixture")
    text=(f"error: {BORROW_ESCAPE_MESSAGE}\n --> negative/borrow_escape.rt:8:1\n  |\n"
          "8 | }\n  | ^\n"
          "note: the borrow is at negative/borrow_escape.rt:7:25\n  |\n"
          f"7 | {rows[6]}\n  | "+" "*24+"^"*7+"\n\nfound 1 error\n")
    require(hashlib.sha256(text.encode()).hexdigest()==BORROW_ESCAPE_DIAGNOSTIC_SHA256,
            "wrong exact reconstructed hosted borrow diagnostic")
    return text


def validate(run,name,source):
    require(run.returncode==1,"wrong exact negative compiler status")
    text=run.stdout
    require(0<len(text.encode())<=65536 and "\r" not in text and "\x1b" not in text,"wrong negative compiler output bounds or encoding")
    if name=="borrow_escape":
        # The actual diagnostic has two independently anchored frames and
        # exactly one terminal error. Require the complete observed bytes
        # (including the note, source, caret, footer and separation). Do not
        # admit note-free guesses or a note on any other negative fixture.
        require(text==borrow_expected(source),"wrong exact borrow escape diagnostic or note")
        return [{"kind":BORROW_ESCAPE_KIND,"line":8,"column":1,"width":1,
                 "note":{"role":"borrow","line":7,"column":25,"width":7}}]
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
    require(not any(x["kind"]==HIDDEN_KIND for x in out) or len(out)==1,
            "hidden-field report must have exactly one diagnostic")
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
    if name in HIDDEN and lines[error].rstrip("\n")=="error: "+hidden_message(name):
        typ,field,col,width,row=HIDDEN[name]
        sibling=PRIVATE[name][1][1];sibling_col=row.index(sibling)+1
        def coherent(new_type,new_field,new_col,new_width):
            bogus=lines.copy()
            bogus[error]=f"error: `{new_type}` has no visible field `{new_field}`\n"
            bogus[loc]=f" --> negative/{name}.rt:6:{new_col}\n"
            bogus[loc+3]="  | "+" "*(new_col-1)+"^"*new_width+"\n"
            return "".join(bogus)
        # Exact near misses: wrong type, wrong field, coherent sibling field,
        # shifted span, truncated width, and a second otherwise valid privacy
        # report. The last must not hide a mixed or duplicate rejection.
        hidden_changes=(
            coherent(typ+"Other",field,col,width),
            coherent(typ,sibling,col,width),
            coherent(typ,sibling,sibling_col,len(sibling)),
            coherent(typ,field,col+1,width-1),
            coherent(typ,field,col,width-1),
            "".join(lines[:count])+"error: a field here is private\n"+
                "".join(lines[loc:loc+4])+"\nfound 2 errors\n",
        )
        require(len(set(hidden_changes))==6 and all(x!=text for x in hidden_changes),
                "duplicate hidden-field corruption")
        for bad in hidden_changes:
            try:
                validate(SimpleNamespace(returncode=1,stdout=bad),name,source)
            except AssertionError:
                pass
            else:
                raise AssertionError("corrupt exact hidden-field diagnostic accepted")
        extra+=len(hidden_changes)
    if name=="borrow_escape":
        require(text==borrow_expected(source),"wrong exact borrow corruption anchor")
        note=loc+4
        require(NOTE_PLACE.fullmatch(lines[note].rstrip("\n")) is not None
                and count==note+5,"wrong exact borrow note control frame")
        original_note="".join(lines[note:note+4])
        rows=source.splitlines()
        def with_note(replacement):
            return "".join(lines[:note])+replacement+"".join(lines[note+4:])
        def coherent_note(row,col,width):
            margin=" "*len(str(row))
            return (f"note: the borrow is at negative/borrow_escape.rt:{row}:{col}\n"
                    f"{margin} |\n{row} | {rows[row-1]}\n"
                    f"{margin} | "+" "*(col-1)+"^"*width+"\n")
        # Every alternative differs from the exact observed bytes. Several
        # are otherwise valid renderer frames, including a different source
        # occurrence of digest or key_id: none names this actual borrow.
        borrow_changes=(
            with_note(""),
            with_note(original_note.replace("the borrow is","the move is",1)),
            with_note(original_note.replace("negative/borrow_escape.rt","src/borrow_escape.rt",1)),
            with_note(coherent_note(6,9,6)),
            with_note(coherent_note(7,26,6)),
            with_note(coherent_note(7,25,6)),
            with_note(coherent_note(7,34,6)),
            alt(error,"error: a borrowed value doesn't live long enough"),
            with_note(original_note+original_note),
            with_note(original_note.replace("&digest","&DIGEST",1)),
        )
        require(len(set(borrow_changes))==10 and all(x!=text for x in borrow_changes)
                and not (set(borrow_changes)&set(changes)),"duplicate exact borrow corruption")
        for bad in borrow_changes:
            try:
                validate(SimpleNamespace(returncode=1,stdout=bad),name,source)
            except AssertionError:
                pass
            else:
                raise AssertionError("corrupt exact borrow diagnostic accepted")
        # Changing a separate declaration while keeping both printed source
        # lines identical must not bypass the complete fixture source seal.
        changed_source=source.replace("TokenKey","OtherKey",1)
        require(changed_source!=source and changed_source.splitlines()[6:8]==rows[6:8],
                "wrong exact borrow source control")
        try:
            validate(run,name,changed_source)
        except AssertionError:
            pass
        else:
            raise AssertionError("wrong exact borrow source accepted")
        extra+=len(borrow_changes)+1
    return len(changes)+3+extra


def expected_controls(name,records):
    return 13+int(name=="raw_bytes")+6*int(any(x["kind"]==HIDDEN_KIND for x in records))+11*int(name=="borrow_escape")

def failure_shape(run,name,source):
    # No raw message, filename, excerpt, argument, exception string, or
    # note text leaves this bounded schema. Lookup exact messages internally.
    original=source.splitlines();lines=run.stdout.splitlines();frames=[]
    classes={k:0 for k in ("typed","hidden-field","private","borrow","other")}
    notes={k:0 for k in ("borrow","move","value","macro","other")}
    for i,line in enumerate(lines):
        if line.startswith("error: "):
            message=line[7:]
            if name in HIDDEN and message==hidden_message(name):
                key="hidden-field"
            elif name in PRIVATE and message in ("a field here is private",
                 "this type has private fields, or may gain more",
                 *("`"+n+"` is private" for n in PRIVATE[name][1])):
                key="private"
            elif name in TYPES and re.fullmatch(r"expected `"+type_name(TYPES[name][0])+r"`, found `"+type_name(TYPES[name][1])+r"`",message):
                key="typed"
            elif name=="borrow_escape" and message in BORROWS:
                key="borrow"
            else:
                key="other"
            classes[key]+=1
        place=PLACE.fullmatch(line);note=NOTE_PLACE.fullmatch(line)
        if line.startswith("note:"):
            roles={"the borrow is":"borrow","the move is":"move","the value is":"value","in the macro call":"macro"}
            notes[roles[note[1]] if note else "other"]+=1
        if not (place or note) or len(frames)>=8:
            continue
        file,r,c=(place.groups() if place else note.groups()[1:])
        valid_file=file=="negative/"+name+".rt"
        # Bound digits before integer conversion; never report arbitrary
        # claimed locations outside the exact fixture's actual source.
        row,col=(int(r),int(c)) if len(r)<=4 and len(c)<=4 else (0,0)
        valid=valid_file and 1<=row<=len(original) and 1<=col<=len(original[row-1])+1
        caret=CARET.fullmatch(lines[i+3]) if i+3<len(lines) else None
        width=len(caret[2]) if caret else 0
        exact=valid and caret is not None and len(caret[1])==col and 1<=width<=len(original[row-1])-col+1
        frames.append({"role":"error" if place else roles[note[1]],"fixture_path":valid_file,
                       "line":row if valid else 0,"column":col if valid else 0,
                       "width":width if exact else 0})
    return {"message_classes":classes,"note_classes":notes,"source_frames":frames}

def hidden_fixture_controls(name,source):
    typ,field,col,width,row=HIDDEN[name]
    require(source.splitlines()[5]==row,"wrong exact hidden-field fixture row")
    text=(f"error: {hidden_message(name)}\n --> negative/{name}.rt:6:{col}\n  |\n"
          f"6 | {row}\n  | "+" "*(col-1)+"^"*width+"\n\nfound 1 error\n")
    # This first reconstructed renderer byte string was independently matched
    # to the actual equal original CI diagnostic digests from both providers.
    if name=="forge_issue":
        require(hashlib.sha256(text.encode()).hexdigest()==FORGE_ISSUE_DIAGNOSTIC_SHA256,
                "wrong reconstructed hosted forge_issue digest")
    run=SimpleNamespace(returncode=1,stdout=text)
    records=validate(run,name,source)
    require(records==[{"kind":HIDDEN_KIND,"line":6,"column":col,"width":width}],
            "wrong exact hidden-field synthetic record")
    count=controls(run,name,source)
    require(count==19==expected_controls(name,records),"wrong hidden-field finite control inventory")
    # Prove the optional failure-shape receipt never propagates unknown data.
    canary="SYNTHETIC_PRIVATE_NEGATIVE_CANARY"
    sanitized=failure_shape(SimpleNamespace(stdout=text+"error: "+canary+"\nnote: "+canary+"\n"),name,source)
    require(sanitized["message_classes"]["hidden-field"]==1 and sanitized["message_classes"]["other"]==1
            and sanitized["note_classes"]["other"]==1 and canary not in json.dumps(sanitized)
            and sanitized["source_frames"]==[{"role":"error","fixture_path":True,
                                             "line":6,"column":col,"width":width}],
            "wrong bounded hidden-field diagnostic shape")
    return count

def borrow_fixture_controls(source):
    text=borrow_expected(source)
    run=SimpleNamespace(returncode=1,stdout=text)
    records=validate(run,"borrow_escape",source)
    require(records==[{"kind":BORROW_ESCAPE_KIND,"line":8,"column":1,"width":1,
                      "note":{"role":"borrow","line":7,"column":25,"width":7}}],
            "wrong exact borrowed lifetime synthetic record")
    count=controls(run,"borrow_escape",source)
    require(count==24==expected_controls("borrow_escape",records),
            "wrong exact borrowed lifetime finite control inventory")
    # Retain only fixed bounded diagnostic classes and actual fixture
    # positions, even when unrelated untrusted note text is present.
    canary="SYNTHETIC_PRIVATE_BORROW_CANARY"
    sanitized=failure_shape(SimpleNamespace(stdout=text+"error: "+canary+"\nnote: "+canary+"\n"),
                            "borrow_escape",source)
    require(sanitized["message_classes"]["borrow"]==1 and sanitized["message_classes"]["other"]==1
            and sanitized["note_classes"]["borrow"]==1 and sanitized["note_classes"]["other"]==1
            and canary not in json.dumps(sanitized)
            and sanitized["source_frames"]==[{"role":"error","fixture_path":True,"line":8,"column":1,"width":1},
                       {"role":"borrow","fixture_path":True,"line":7,"column":25,"width":7}],
            "wrong bounded borrowed lifetime diagnostic shape")
    return count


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
