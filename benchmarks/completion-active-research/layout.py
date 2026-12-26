#!/usr/bin/env python3
"""Read only exact strict same-owned ELFs; no server or benchmark execution."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import struct
import sys
if not sys.flags.isolated or not sys.dont_write_bytecode:
    raise SystemExit("use exact python3 -I -B research source")
sys.path.insert(0,str(Path(__file__).resolve().parent))
import dual_image as dual
import check_native
from strict_build_inputs import digest, exact_json, write_new, canonical_json
import strict_graph

NAME="fang::pool::completion::impl-Drop-for-Cell::drop"
need=dual.need
OLD_REFERENCE={"bytes":610608,"sha256":"3c5214738bd7a2ecbffde71742a924a47e8c60ca7e7a675b8e104a97af21feb8"}


def symbol(raw):
    rows=[]
    for line in raw.decode("utf-8",errors="strict").splitlines():
        m=re.fullmatch(r"([0-9a-fA-F]+) ([0-9a-fA-F]+) ([tT]) (.+)",line)
        if m is not None and m[4]==NAME:
            rows.append((int(m[1],16),int(m[2],16)))
    need(len(rows)==1 and rows[0][0]>0 and 0<rows[0][1]<=65536,"missing unique exact last-owner symbol")
    return rows[0]


def elf_symbol_bytes(data,start,size):
    # Read the exact file-backed symbol bytes, not a disassembler-only
    # estimate or a virtual page range. PF_X is 1, not PF_R (4).
    need(type(start) is int and type(size) is int and start>0 and 0<size<=65536
         and len(data)>=64 and data[:7]==b"\x7fELF\x02\x01\x01",
         "wrong exact ELF64 little-endian symbol range")
    (kind,machine,version,entry,phoff,shoff,flags,ehsize,entsize,count,
     shentsize,shcount,shstrings)=struct.unpack_from("<HHIQQQIHHHHHH",data,16)
    need(kind in (2,3) and machine==62 and version==1 and ehsize==64 and entsize==56
         and 1<=count<=1024 and 64<=phoff<=len(data) and phoff+count*entsize<=len(data),
         "wrong exact x86_64 ELF program-header table")
    selected=[]
    for i in range(count):
        role,flags,offset,vaddr,paddr,filesz,memsz,align=struct.unpack_from("<IIQQQQQQ",data,phoff+i*entsize)
        if role!=1:
            continue
        need(filesz<=memsz and offset+filesz<=len(data) and vaddr+memsz<=2**64
             and (align in (0,1) or (align & (align-1)==0 and offset%align==vaddr%align)),
             "invalid ELF load segment extent/alignment")
        if flags&1 and vaddr<=start and start+size<=vaddr+filesz:
            pos=offset+start-vaddr
            selected.append(data[pos:pos+size])
    need(len(selected)==1 and len(selected[0])==size,
         "symbol is not uniquely covered by an executable file-backed ELF load segment")
    return selected[0]


def memory_atomic(encoded,text):
    # Decode the explicit LOCK prefix from actual x86 bytes; do not
    # miss a preceding data/address/segment/acquire/release prefix or
    # count operand/comment text that happens to contain "lock".
    legacy={0xf0,0xf2,0xf3,0x2e,0x36,0x3e,0x26,0x64,0x65,0x66,0x67}
    i=0
    while i<len(encoded) and (encoded[i] in legacy or 0x40<=encoded[i]<=0x4f):
        i+=1
    need(i<len(encoded),"prefix-only or incomplete static x86 instruction")
    prefix=encoded[:i];opcode=encoded[i:]
    locked=0xf0 in prefix
    need(prefix.count(b"\xf0")<=1,"duplicate LOCK prefix")
    tokens=text.split()
    printed_prefix={"lock","xacquire","xrelease","rep","repe","repz","repne","repnz","bnd",
                    "data16","addr32","rex","cs","ds","es","ss","fs","gs","notrack"}
    j=0
    while j<len(tokens) and (tokens[j] in printed_prefix or tokens[j].startswith("rex.")):
        j+=1
    need(j<len(tokens) and (("lock" in tokens[:j])==locked),
         "actual LOCK byte disagrees with decoded instruction prefix")
    mnemonic=tokens[j]
    need(re.fullmatch(r"[a-z][a-z0-9_.]*",mnemonic) is not None,"unknown or pseudo instruction mnemonic")
    implicit_xchg=False
    if opcode[0] in (0x86,0x87):
        need(len(opcode)>=2 and mnemonic=="xchg","invalid actual XCHG opcode/decoder")
        implicit_xchg=opcode[1]>>6!=3
        need(implicit_xchg==("PTR" in text),"actual XCHG memory operand disagreement")
    cmpxchg=locked and (opcode[:2] in (b"\x0f\xb0",b"\x0f\xb1") or
             (len(opcode)>=3 and opcode[:2]==b"\x0f\xc7" and (opcode[2]>>3)&7==1))
    need(not cmpxchg or mnemonic in ("cmpxchg","cmpxchg8b","cmpxchg16b"),
         "actual CMPXCHG opcode/decoder disagreement")
    return {"text":text,"explicit_lock":locked,"implicit_memory_xchg":implicit_xchg,
            "locked_cmpxchg":cmpxchg} if locked or implicit_xchg else None


def instructions(raw,start,size,expected_bytes):
    rows=[];cursor=start;code=bytearray()
    for line in raw.decode("utf-8",errors="strict").splitlines():
        # GNU objdump -z --insn-width=16 writes every x86 instruction
        # on one line, including zero bytes. Reject malformed, skipped,
        # wrapped/interior, (bad), and pseudo-byte decodes.
        m=re.fullmatch(r"\s*([0-9a-f]+):[ \t]+([0-9a-f]{2}(?: [0-9a-f]{2})*) *\t[ \t]*(\S.*)",line)
        if m is None:
            need(re.match(r"\s*[0-9a-f]+:",line) is None,"malformed or byte-less instruction row")
            continue
        address=int(m[1],16);encoded=bytes.fromhex(m[2]);text=m[3].strip()
        need(address==cursor and 1<=len(encoded)<=15 and address+len(encoded)<=start+size
             and text and not text.startswith(("(bad)",".byte",".word",".long",".quad","(disassembler")),
             "noncontiguous, unknown or invalid static instruction")
        cursor+=len(encoded);code.extend(encoded);rows.append((address,text,encoded))
    need(rows and cursor==start+size and len(code)==size and bytes(code)==expected_bytes,
         "incomplete symbol decode or decoded bytes differ from actual executable PT_LOAD range")
    atomic=[v for _,text,encoded in rows if (v:=memory_atomic(encoded,text)) is not None]
    return {"instructions":len(rows),"locked_memory_instructions":len(atomic),
            "atomic_instructions":atomic,
            "explicit_stack_adjustments":[text for _,text,_ in rows if re.match(r"(?:sub|add)\s+rsp,",text)],
            "decoded_bytes":len(code),"decoded_symbol_sha256":digest(bytes(code))["sha256"],
            "full_contiguous_file_backed_decode":True}


def tool(words):
    result=subprocess.run(words,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=180,check=True)
    need(not result.stderr and 0<len(result.stdout)<=64*1024*1024,"wrong bounded ELF observation output")
    return result.stdout


def observe(binary,key,out,identity):
    data=check_native.bounded(binary)
    need(identity["native_sha256"]==identity["verdict_sha256"]==digest(data)["sha256"]
         and identity["native_bytes"]==len(data) and data.startswith(b"\x7fELF") and identity["no_fallback"] is True,
         "wrong exact strict installed ELF for static analysis")
    raw=tool(["nm","-S","--defined-only","-C",str(binary)])
    start,size=symbol(raw)
    dis=tool(["objdump","-z","-d","-Mintel","--insn-width=16","--start-address="+str(start),
              "--stop-address="+str(start+size),str(binary)])
    decoded=instructions(dis,start,size,elf_symbol_bytes(data,start,size))
    need(check_native.bounded(binary)==data,"actual ELF changed during inspection")
    # Retain exact bounded selected symbol output, no other raw host paths.
    # objdump's filename heading includes a scratch path; normalize only
    # that heading after parsing instructions and keep the raw digest.
    text=dis.decode("utf-8")
    heading=str(binary)+":"
    need(text.count(heading)==1,"unexpected objdump filename heading")
    normalized=text.replace(heading,key+":",1).encode()
    write_new(out/(key+"-drop-assembly.txt"),normalized)
    info={"revision":identity["revision"],"tree":identity["tree"],"binary":digest(data),
          "graph_projection_sha256":identity["projection_sha256"],
          "symbol":NAME,"symbol_start":start,"symbol_bytes":size,
          "nm_raw_sha256":digest(raw)["sha256"],"objdump_raw_sha256":digest(dis)["sha256"],
          "assembly_sha256":digest(normalized)["sha256"],**decoded}
    return info


def static_status(reference_match,observed_old,reduced):
    need(all(type(v) is bool for v in (reference_match,observed_old,reduced)),"wrong static gate predicates")
    if not reference_match:
        return "old-reference-identity-drift-no-comparative-claim"
    return "static-atomic-reduction-observed" if observed_old and reduced else "static-reduction-not-established"


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bin-dir",required=True,type=Path);parser.add_argument("--output",required=True,type=Path)
    args=parser.parse_args();out=args.output;ctx=dual.context()
    ag=exact_json(check_native.bounded(out/"drop-aggregate.json",1024*1024))
    need(ag["schema"]=="fang-553-exclusive-drop-aggregate-v1" and all(ag[k]==v for k,v in ctx.items())
         and ag["candidate"]==dual.P and ag["candidate_tree"]==dual.P_TREE
         and ag["status"]=="four-positive-two-causal-native-controls-replayed",
         "missing complete actual native control aggregate")
    versions={}
    for name in ("nm","objdump"):
        first=tool([name,"--version"]).splitlines()[0].decode("ascii",errors="strict")
        need(first.startswith("GNU "+name+" ") and len(first)<=256,"unexpected actual GNU binutils tool identity")
        versions[name]=first
    rows={}
    for role,revision,tree in (("base",dual.BASE,dual.BASE_TREE),("head",dual.P,dual.P_TREE)):
        key="owned-"+role;root=out/"strict"/key;binary=args.bin_dir/key
        identity=exact_json(check_native.bounded(out/(key+"-native.json"),1024*1024))
        need(identity["revision"]==revision and identity["tree"]==tree and identity["role"]=="owned"
             and identity["fixture_sha256"]=="330dae71ba5dca38774320ace829f6e3dad45a0c7fa7de72bb4bec499e298568"
             and identity["strict_graph_controls"]==list(strict_graph.CONTROL_NAMES)
             and check_native.bounded(root/"verdict.elf")==check_native.bounded(root/"published.elf")==check_native.bounded(binary),
             "wrong exact strict same-owned ELF identity")
        rows[role]=observe(binary,key,out,identity)
    old=rows["base"];new=rows["head"]
    reference_match=old["binary"]==OLD_REFERENCE
    reduced=old["locked_memory_instructions"]>new["locked_memory_instructions"]
    observed_old=any(t["locked_cmpxchg"] is True for t in old["atomic_instructions"])
    status=static_status(reference_match,observed_old,reduced)
    receipt={"schema":"fang-553-exclusive-drop-static-v1",**ctx,"status":status,
             "candidate":dual.P,"candidate_tree":dual.P_TREE,"rows":rows,"binutils":versions,
             "native_aggregate_sha256":digest(check_native.bounded(out/"drop-aggregate.json"))["sha256"],
             "old_reference_elf":OLD_REFERENCE,"old_reference_exact_match":reference_match,
             "old_observed_lock_cmpxchg":observed_old,"static_memory_atomic_reduction":reduced if reference_match else None,
             "timed_samples":0,"server_executed":False,
             "scope":"Actual strict ELF static symbol only; not dynamic lock count, CPU, RSS or latency benefit."}
    write_new(out/"static-receipt.json",canonical_json(receipt))
    summary="## #553 exclusive last-owner research\n\n"+status+"\n\n"
    summary+="Four fresh full 308-name proof/native/exchange images, two separate actual targeted causal native refusals.\n\n"
    if reference_match:
        summary+="Same-owned strict O3 exact historical old/new symbol: "+str(old["symbol_bytes"])+" → "+str(new["symbol_bytes"])+" bytes, "
        summary+=str(old["locked_memory_instructions"])+" → "+str(new["locked_memory_instructions"])+" static memory-atomic instructions.\n\n"
    else:
        summary+="The freshly proved old ELF did not match the exact historical reference. Retained separate actual static images; no comparative reduction claim.\n\n"
    summary+="No timed benchmark server samples; ordinary H1 and full current-base PR gates remain separate.\n"
    (out/"summary.md").write_text(summary)
    need(status=="static-atomic-reduction-observed","actual old reference or relevant static work reduction not established")


if __name__=="__main__":
    main()
