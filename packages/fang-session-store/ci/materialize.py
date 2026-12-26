"""Actual conditional proof publication, image and provider verification."""
import hashlib
import pathlib
import re
import subprocess
import tempfile
import os

def require(ok,message):
    if not ok:
        raise AssertionError(message)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def validate(work,report,provider,graph,controls):
    shared=graph.exact_module("store_lifecycle_material",graph.SIBLING/"materialize.py",
        "2d6b4714139d9f6c0968c1a1f12bd63b134cc72bdc3cf30886879c799761bc49")
    ledger_checker=graph.exact_module("store_api_ledger",graph.HERE.parent.parent/"fang-api-auth"/"ci"/"check_verdict.py",
        "3c4665d0cd96f6e2a10e7e7742f27607fd3fa56921f4b6666cac6419a2475cd8")
    require(provider in ("system","isolated") and report["axioms"]==list(graph.AXIOMS)
        and sorted(graph.AXIOMS)==ledger_checker.AXIOMS,"wrong existing conditional import scope")
    directory=report["directory"]
    require(graph.base.BUILD_PATH.fullmatch(directory),"wrong configured materialization root")
    root,alias=work/directory,work/"bazel-bin"
    require(root.is_dir() and alias.is_symlink() and alias.resolve(strict=True)==root.resolve(strict=True),"wrong exact configured bazel-bin alias")
    def leaf(filename,cap,executable=False):
        rel=pathlib.PurePosixPath(filename)
        require(not rel.is_absolute() and ".." not in rel.parts,"wrong selected relative artifact path")
        return shared.leaf(root/str(rel.parent),alias/str(rel.parent),rel.name,cap,executable)
    compiler,_=leaf(graph.RATTLE+"/rattle",256*1024*1024,True)
    original=pathlib.Path(os.environ["RATTLE_WORKSPACE"])/"build"/"rattle"
    require(sha(compiler)=="f33002fbf311d44a0c1d4df229dbcbed5bdb06e401a992fb12f615fdc35747e0"
        and original.is_file() and sha(original.read_bytes())==sha(compiler),"wrong actual pinned compiler bytes")
    names=graph.TARGETS[report["mode"]]
    require(report["verdicts"]==sorted(directory+"/"+x+".verdict" for x in names),"wrong exact verdict receipt")
    def selected_pair(read,name):
        verdict,vi=read(name+".verdict",shared.MAX_ELF)
        published,pi=read(name,shared.MAX_ELF,True)
        image,ii=read(name+"_image",shared.MAX_ELF,True)
        ledger,li=read(name+".verdict.axioms",32768)
        require(len({vi,pi,ii,li})==4 and verdict==published
            and verdict.startswith(b"\x7fELF\x02\x01") and image.startswith(b"\x7fELF\x02\x01"),"wrong real conditional verdict/publication/image identity")
        return verdict,published,image,ledger
    def pair_controls(name,values):
        with tempfile.TemporaryDirectory(prefix="store-material-control-") as raw:
            tmp=pathlib.Path(raw); dest=tmp/"exact"; dest.mkdir(); via=tmp/"bazel-bin";via.symlink_to(dest,target_is_directory=True)
            files=(name+".verdict",name,name+"_image",name+".verdict.axioms")
            for filename,data in zip(files,values):
                path=dest/filename;path.write_bytes(data);path.chmod(0o700 if filename in (name,name+"_image") else 0o600)
            def read(filename,cap,executable=False):
                require(via.is_symlink() and via.resolve(strict=True)==dest.resolve(strict=True),"wrong exact configured bazel-bin alias")
                return shared.leaf(dest,via,filename,cap,executable)
            def rejected(reason):
                try:
                    selected_pair(read,name)
                except AssertionError as error:
                    require(str(error)==reason,"wrong corruption materialization refusal")
                else:
                    raise AssertionError("corrupt actual materialized pair accepted")
            require(selected_pair(read,name)==values,"actual copied materialization refused")
            pub=dest/name
            pub.write_bytes(values[1][:-1]);rejected("wrong real conditional verdict/publication/image identity")
            pub.unlink();rejected("missing or wrong configured output leaf")
            pub.symlink_to(dest/(name+".verdict"));rejected("missing or wrong configured output leaf")
            pub.unlink();os.link(dest/(name+".verdict"),pub);pub.chmod(0o700)
            rejected("wrong real conditional verdict/publication/image identity")
            pub.unlink();pub.write_bytes(values[1]);pub.chmod(0o700)
            via.unlink();via.symlink_to(tmp,target_is_directory=True);rejected("wrong exact configured bazel-bin alias")
            via.unlink();via.symlink_to(dest,target_is_directory=True)
            image=dest/(name+"_image");image.unlink();rejected("missing or wrong configured output leaf")
            image.write_bytes(values[2]);image.chmod(0o700)
            require(selected_pair(read,name)==values,"restored actual materialization refused")
        return 6
    def ledger_control(data,headers):
        text=data.decode("utf-8"); block="\n".join(ledger_checker.LEDGER_BLOCKS[0])
        variants=(text.replace(block,"",1),text.replace(block,block+"\n"+block,1),text.replace("axiom ","not-axiom ",1),
            text.replace("Its type is","Other type is",1),text.replace(ledger_checker.LEDGER_FOOTER[0],"false footer",1),text+"axiom synthetic\n")
        for changed in variants:
            require(changed!=text,"ledger control no-op")
            try:
                ledger_checker.ledger_headers(changed)
            except AssertionError:
                pass
            else:
                raise AssertionError("corrupt actual imported ledger accepted")
        require(ledger_checker.ledger_headers(text)==headers,"restored ledger differs")
        return len(variants)
    records,ledgers={},[]
    for name in names:
        verdict,published,image,ledger=selected_pair(leaf,name)
        headers=ledger_checker.ledger_headers(ledger.decode("utf-8"));ledgers.append(headers)
        require(len(headers)==10,"wrong actual existing ledger scope")
        root_bytes,_=leaf(name+"_image_root.rs",8192)
        imports,_=leaf(name+".imports.o",shared.MAX_ELF)
        require(imports.startswith(b"\x7fELF\x02\x01"),"wrong actual imports object format")
        root_lines=root_bytes.decode("utf-8").splitlines()
        require(root_bytes.endswith(b"\n") and root_lines[:2]==["#![no_main]",
            '#[link(name = "'+name+'.imports.o", kind = "static", modifiers = "+verbatim")] unsafe extern "C" {}']
            and len(root_lines)==4 and sorted(root_lines[2:])==sorted(["extern crate "+name+"_shims_crate;","extern crate fang_tls_openssl_shims_crate;"]),
            "wrong actual generated foreign-image root")
        selected=report["images"][name]
        require(selected["image"]==directory+"/"+name+"_image" and selected["root"]==directory+"/"+name+"_image_root.rs"
            and selected["imports"]==directory+"/"+name+".imports.o","wrong selected foreign-image role receipt")
        archives={key:sha(leaf(path.removeprefix(directory+"/"),shared.MAX_ELF)[0]) for key,path in selected["shims"].items()}
        private=sorted(path.rsplit("/",1)[-1] for path in selected["provider_archives"])
        private_hashes={path:sha(leaf(path.removeprefix(directory+"/"),shared.MAX_ELF)[0]) for path in selected["provider_archives"]}
        require(private==(["libfang_openssl35_crypto.a","libfang_openssl35_ssl.a"] if provider=="isolated" else []),"wrong selected private provider archives")
        facts={}
        for binary in (name,name+"_image"):
            raw=subprocess.run(["readelf","-d",str(root/binary)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30,check=False)
            require(raw.returncode==0 and not raw.stderr and 0<len(raw.stdout)<=1024*1024,"wrong dynamic-section evidence")
            needed=re.findall(rb"\(NEEDED\).*?\[([^]]+)\]",raw.stdout)
            chosen=sorted(x.decode("ascii") for x in needed if x.startswith((b"libssl",b"libcrypto")))
            require(chosen==([] if provider=="isolated" else ["libcrypto.so.3","libssl.so.3"]),"wrong actual provider dynamic library selection")
            facts[binary]={"openssl_needed":chosen,"raw_sha256":sha(raw.stdout)}
        symbols=subprocess.run(["nm","--defined-only",str(root/(name+"_image"))],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30,check=False)
        require(symbols.returncode==0 and not symbols.stderr and 0<len(symbols.stdout)<=32*1024*1024,"wrong conditional image symbol evidence")
        rand=sum(line.split()[-1:]==[b"RAND_bytes"] for line in symbols.stdout.splitlines())
        require(rand==(1 if provider=="isolated" else 0),"wrong isolated symbol decision")
        records[name]={"verdict_sha256":sha(verdict),"published_sha256":sha(published),"bytes":len(verdict),
            "image_sha256":sha(image),"image_bytes":len(image),"imports_sha256":sha(imports),"image_root_sha256":sha(root_bytes),
            "shim_archives":archives,"ledger_sha256":sha(ledger),"ledger_headers":headers,
            "ledger_controls":ledger_control(ledger,headers) if controls else 0,
            "actual_materialization_controls":pair_controls(name,(verdict,published,image,ledger)) if controls else 0,
            "provider_archives":private,"provider_archive_sha256":private_hashes,"elf":facts,
            "rand_defined_count":rand,"image_symbols_sha256":sha(symbols.stdout),"distinct_inodes_byte_equal_publication":True}
    require(all(x==ledgers[0] for x in ledgers),"plain and IO conditional import scope disagrees")
    if report["mode"]=="native":
        generated,_=leaf("fang_session_store.tests.test-list",8192)
        launcher,_=leaf("session_store_test.sh",4096,True)
        require(launcher==b'#!/bin/sh\nexec ../rattle+/bazel/run_tests.sh session_store_test_harness session_store_test_io_harness fang_session_store.tests.test-list "$@"\n',
            "wrong actual exact native launcher")
        runfiles=root/"session_store_test.sh.runfiles"; runner=runfiles/"rattle+"/"bazel"/"run_tests.sh"
        pinned=pathlib.Path(os.environ["RATTLE_WORKSPACE"])/"bazel"/"run_tests.sh"
        require(runner.is_file() and runner.samefile(pinned) and sha(runner.read_bytes())=="cc9234934ca299099b11badacbebc1a77a7721613fcb1aeb4ab3246d301c4ec2","wrong pinned runfiles runner")
        for filename in (*graph.NATIVE,"fang_session_store.tests.test-list"):
            actual=runfiles/"_main"/filename
            require(actual.is_file() and actual.samefile(root/filename),"wrong actual native runfiles output")
        shared.LIST_ROW=re.compile(rb"([0-9a-f]{16}) (fang_session_store::tests::[a-z0-9_]+)")
        rows=shared.list_rows(generated,report["native_names"])
        for identifier,_ in rows:
            shared.direct_plain((root/graph.NATIVE[0]).resolve(strict=True),identifier)
        records["native"]={"test_list_sha256":sha(generated),"runner_sha256":sha(launcher),"direct_plain_ids":len(rows),
            "actual_test_names":sorted(x[1] for x in rows),"pinned_runfiles_runner_sha256":sha(runner.read_bytes()),
            "test_list_controls":shared.list_controls(generated,report["native_names"]) if controls else 0}
    return records
