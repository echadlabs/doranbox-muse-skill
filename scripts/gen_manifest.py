#!/usr/bin/env python3
"""muse-skill/manifest.json(파일별 SHA-256) 생성·검증. 표준 라이브러리만.

  python3 scripts/gen_manifest.py            # manifest.json 다시 쓰기
  python3 scripts/gen_manifest.py --check    # 실제 파일과 비교 (불일치 시 종료코드 1)
  python3 scripts/gen_manifest.py --sha256sum | shasum -a 256 -c -   # shasum 형식 출력
"""
import argparse
import hashlib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MANIFEST = os.path.join(ROOT, "manifest.json")
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache"}
SKIP_FILES = {"manifest.json", ".DS_Store"}


def current_hashes() -> dict:
    out = {}
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for name in sorted(filenames):
            if name in SKIP_FILES or name.endswith(".pyc"):
                continue
            path = os.path.join(dirpath, name)
            rel = os.path.relpath(path, ROOT).replace(os.sep, "/")
            with open(path, "rb") as f:
                out[rel] = hashlib.sha256(f.read()).hexdigest()
    return dict(sorted(out.items()))


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--check", action="store_true")
    p.add_argument("--sha256sum", action="store_true")
    args = p.parse_args()
    files = current_hashes()
    if args.sha256sum:
        with open(MANIFEST, encoding="utf-8") as f:
            recorded = json.load(f)["files"]
        for rel, digest in recorded.items():
            print("%s  %s" % (digest, rel))
        return 0
    if args.check:
        with open(MANIFEST, encoding="utf-8") as f:
            recorded = json.load(f)["files"]
        bad = sorted(k for k in set(files) | set(recorded) if files.get(k) != recorded.get(k))
        for k in bad:
            print("MISMATCH %s" % k)
        print("OK %d files" % len(files) if not bad else "FAILED %d of %d" % (len(bad), len(files)))
        return 1 if bad else 0
    with open(MANIFEST, "w", encoding="utf-8") as f:
        json.dump({"algorithm": "sha256", "files": files}, f, indent=2)
        f.write("\n")
    print("wrote %d entries" % len(files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
