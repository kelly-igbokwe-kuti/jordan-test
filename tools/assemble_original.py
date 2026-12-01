#!/usr/bin/env python3
"""Forensic reconstruction from owner-authorized browser/build exports.

Offline only: NO requests to the protected website, rate-limit workarounds,
credentials, API responses, streams, or brute force.
Use with saved browser HAR (response bodies), Saved Page ZIPs or a static build
directory supplied by the site owner.

Example:
 python tools/assemble_original.py --input public.har --input saved.zip \
    --input path/to/.vercel/output/static --output site --report reports/assembly.json
"""
import argparse
import base64
import hashlib
import json
import mimetypes
import re
from collections import defaultdict
from pathlib import Path, PurePosixPath
from urllib.parse import urljoin, urlsplit, unquote
from zipfile import ZipFile, BadZipFile

HOST = "animemax-nu.vercel.app"
BASE = "https://" + HOST
ALLOWED = {".html",".htm",".js",".mjs",".css",".svg",".png",".jpg",".jpeg",
           ".gif",".webp",".avif",".ico",".woff",".woff2",".ttf",".otf",
           ".wasm",".webmanifest",".map",".txt",".json"}
# Video playback belongs to its licensed source; no stream or login copying.
SKIP_DIRS = {"node_modules", ".git", ".next/server", ".vercel/output/functions",
             "api", "auth", "account", "billing", "payment", "session",
             "private", "server", "watch", "stream", "user", "profile"}
SKIP_NAMES = {".env",".env.local",".env.production",".npmrc","credentials.json",
              "service-account.json","id_rsa","id_ed25519","package-lock.json",
              "yarn.lock","pnpm-lock.yaml"}
MAX_FILES, MAX_BYTES, MAX_SINGLE = 5000, 300 * 1024 * 1024, 25 * 1024 * 1024
MIMES = {"text/html",".html","application/javascript","text/javascript","text/css",
         "image/svg+xml","font/woff2","application/wasm"}

def safe_path(raw):
    raw = unquote(raw).replace("\\", "/").lstrip("/")
    if not raw or len(raw)>600:
        return None
    if "?" in raw or "#" in raw:
        return None
    path = PurePosixPath(raw)
    if any(p in {"", ".", ".."} or p.startswith(".") or p.lower() in SKIP_DIRS
           for p in path.parts):
        return None
    if path.name.lower() in SKIP_NAMES or path.suffix.lower() not in ALLOWED:
        return None
    if not re.fullmatch(r"[a-zA-Z0-9_@.+/%= -]+", raw):
        return None
    return path

def translated_path(raw):
    # Vercel output/static, Next.js .next/static and plain browser saves
    # are not the same directory layout. Translate only known web-root layouts.
    raw = raw.replace("\\","/").lstrip("/")
    markers = (
        "/.vercel/output/static/", ".vercel/output/static/",
        "/.next/static/", ".next/static/",
        "/out/", "/dist/", "/build/"
    )
    for marker in markers:
        if marker in raw:
            suffix=raw.split(marker,1)[1]
            return "_next/static/"+suffix if ".next/static/" in marker else suffix
    return raw

def source_bytes_from_har(entry):
    content=entry.get("response",{}).get("content",{})
    value=content.get("text")
    if not isinstance(value,str):
        return None
    try:
        if content.get("encoding")=="base64":
            return base64.b64decode(value,validate=True)
        return value.encode("utf-8")
    except (ValueError, UnicodeEncodeError):
        return None

class Assembly:
    def __init__(self,output):
        self.root=Path(output)
        self.files={}
        self.conflicts=[]
        self.omitted=defaultdict(int)
        self.total=0
        self.sources=[]
    def add(self,raw,blob,from_source):
        path=safe_path(translated_path(raw))
        if path is None:
            self.omitted["disallowed_path"]+=1
            return
        if not blob or len(blob)>MAX_SINGLE:
            self.omitted["too_large_or_empty"]+=1
            return
        if len(self.files)>=MAX_FILES or self.total+len(blob)>MAX_BYTES:
            self.omitted["budget_exceeded"]+=1
            return
        relative=path.as_posix()
        sha=hashlib.sha256(blob).hexdigest()
        if relative in self.files:
            if self.files[relative]["sha256"] != sha:
                self.conflicts.append({
                    "path":relative,
                    "kept_from":self.files[relative]["source"],
                    "different_source":from_source
                })
            else:
                self.omitted["duplicate"]+=1
            return
        target=self.root.joinpath(*path.parts)
        if target.is_symlink() or any(parent.is_symlink() for parent in target.parents if parent!=self.root.parent):
            self.omitted["symlink_path"]+=1
            return
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(blob)
        self.files[relative]={"bytes":len(blob),"sha256":sha,"source":from_source}
        self.total+=len(blob)
    def import_har(self,path):
        obj=json.loads(Path(path).read_text(encoding="utf-8"))
        entries=obj.get("log",{}).get("entries",[])
        if len(entries)>40000:
            raise ValueError("Too many HAR entries")
        for entry in entries:
            request=entry.get("request",{})
            response=entry.get("response",{})
            u=urlsplit(request.get("url",""))
            if request.get("method")!="GET" or u.hostname!=HOST or u.scheme!="https":
                self.omitted["other_origin_or_method"]+=1
                continue
            if int(response.get("status",0))!=200:
                self.omitted["non_200"]+=1
                continue
            if u.path=="/":
                dest="index.html"
            elif u.path.endswith("/"):
                dest=u.path.lstrip("/")+"index.html"
            elif PurePosixPath(u.path).suffix:
                dest=u.path.lstrip("/")
            else:
                dest=u.path.lstrip("/")+"/index.html"
            blob=source_bytes_from_har(entry)
            if blob is None:
                self.omitted["har_no_response_body"]+=1
                continue
            self.add(dest,blob,str(path))
        self.sources.append({"kind":"har","path":str(path),"entries":len(entries)})
    def import_zip(self,path):
        with ZipFile(path) as archive:
            members=[i for i in archive.infolist() if not i.is_dir()]
            if len(members)>20000:
                raise ValueError("Too many ZIP members")
            paths=[PurePosixPath(i.filename.replace("\\","/")) for i in members]
            # Browser ZIPs often have one enclosing folder, which is not the web root.
            enclosing=(paths[0].parts[0] if paths and
                       all(len(p.parts)>1 and p.parts[0]==paths[0].parts[0] for p in paths) else None)
            for item,source_path in zip(members,paths):
                if item.file_size>MAX_SINGLE:
                    self.omitted["too_large_or_empty"]+=1
                    continue
                if (item.external_attr>>16)&0o170000 == 0o120000:
                    self.omitted["symlink"]+=1
                    continue
                parts=source_path.parts[1:] if enclosing else source_path.parts
                relative="/".join(parts)
                if safe_path(translated_path(relative)) is None:
                    self.omitted["disallowed_path"]+=1
                    continue
                self.add(relative,archive.read(item),str(path))
        self.sources.append({"kind":"zip","path":str(path),"entries":len(members)})
    def import_directory(self,path):
        root=Path(path).resolve()
        count=0
        for file in sorted(root.rglob("*")):
            if not file.is_file() or file.is_symlink():
                continue
            count+=1
            if count>20000:
                raise ValueError("Too many input files")
            rel=file.relative_to(root).as_posix()
            if safe_path(translated_path(rel)) is None:
                self.omitted["disallowed_path"]+=1
                continue
            if file.stat().st_size>MAX_SINGLE:
                self.omitted["too_large_or_empty"]+=1
                continue
            self.add(rel,file.read_bytes(),str(path))
        self.sources.append({"kind":"directory","path":str(path),"entries":count})
    def find_entrypoint(self):
        if "index.html" in self.files:
            return
        choices=[name for name in self.files if name.lower().endswith((".html",".htm"))
                 and "/" not in name]
        if len(choices)==1:
            source=self.root/choices[0]
            self.add("index.html",source.read_bytes(),"entrypoint alias from "+choices[0])
    def dependency_graph(self):
        # Parse only local text files. URLs are only *reported*, never fetched.
        missing=set()
        found=set()
        links=defaultdict(list)
        pattern=re.compile(r"""(?:(?:src|href)\s*=\s*['"]([^'"]+)['"]|url\(\s*['"]?([^'")]+)|(?:['"])((?:/_next/|/_nuxt/|/assets/|/static/)[^'"]+\.(?:js|css|svg|png|woff2?|webp)))""",re.I)
        for path in sorted(self.files):
            if not path.endswith((".html",".htm",".css",".js",".mjs")):
                continue
            target=self.root/path
            if target.stat().st_size>10*1024*1024:
                continue
            content=target.read_text(encoding="utf-8",errors="replace")
            for m in pattern.finditer(content):
                ref=next((x for x in m.groups() if x),None)
                if not ref or ref.startswith(("data:","#","blob:","javascript:","mailto:")):
                    continue
                if ref.startswith("//"):
                    continue
                full=urlsplit(urljoin(BASE+"/"+path,ref))
                if full.hostname!=HOST:
                    continue
                candidate=full.path.lstrip("/")
                if not candidate or not PurePosixPath(candidate).suffix:
                    continue
                if safe_path(candidate) is None:
                    continue
                links[path].append(candidate)
                if candidate in self.files:
                    found.add(candidate)
                else:
                    missing.add(candidate)
        return {"references_found":len(found),"references_missing":len(missing),
                "missing":sorted(missing)[:500],
                "edges":{p:sorted(set(v))[:120] for p,v in links.items()}}
    def report(self):
        self.find_entrypoint()
        graph=self.dependency_graph()
        return {
            "source_host":HOST,"offline_only":True,
            "source_inputs":self.sources,
            "files_written":len(self.files),"total_bytes":self.total,
            "has_index_html":"index.html" in self.files,
            "conflicts":self.conflicts[:100],"omitted":dict(self.omitted),
            "dependencies":graph,
            "files":self.files,
            "limitations":[
                "Never accessed the origin; original only to extent supplied in owner-authorized exports",
                "HAR without response bodies cannot yield site assets",
                "Dynamic backend APIs, logged-in routes and streams are outside scope",
                "Files require separate validation before public redistribution"
            ]
        }

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input",action="append",required=True,
                        help="Sanitized HAR, saved-page ZIP, or original static-build directory; repeatable")
    parser.add_argument("--output",default="site")
    parser.add_argument("--report",default="reports/assembly.json")
    args=parser.parse_args()
    ass=Assembly(args.output)
    for raw in args.input:
        path=Path(raw)
        if path.is_dir():
            ass.import_directory(path)
        elif path.suffix.lower()==".zip":
            ass.import_zip(path)
        elif path.suffix.lower()==".har":
            ass.import_har(path)
        else:
            parser.error(f"Unsupported input (must be directory, .zip, or .har): {path}")
    result=ass.report()
    output=Path(args.report)
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
    print("ASSEMBLY_SUMMARY",json.dumps({
        "files":result["files_written"],"bytes":result["total_bytes"],
        "html":result["has_index_html"],
        "missing_links":result["dependencies"]["references_missing"],
        "conflicts":len(result["conflicts"])
    }))
    if not result["has_index_html"]:
        print("INCOMPLETE: no index.html; owner source/build or browser HTML is still required")

if __name__=="__main__":
    main()
