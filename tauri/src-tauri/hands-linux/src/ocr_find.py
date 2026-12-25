#!/usr/bin/env python3
# Read words off a screenshot with Tesseract and return boxes for a query. Used when AT-SPI cannot see page text
# (Chrome on this desktop exposes window frames only).
import json
import os
import shutil
import subprocess
import sys


def data_dir():
    return os.environ.get("JARVIS_DATA_DIR") or os.path.join(os.path.expanduser("~"), "Jarvis", "Data")


def tesseract():
    env = os.environ.copy()
    local = os.path.join(data_dir(), "ocr")
    bin_path = os.environ.get("JARVIS_TESSERACT") or shutil.which("tesseract")
    if not bin_path:
        cand = os.path.join(local, "usr", "bin", "tesseract")
        if os.path.isfile(cand):
            bin_path = cand
            lib = os.path.join(local, "usr", "lib", "x86_64-linux-gnu")
            env["LD_LIBRARY_PATH"] = lib + ((":" + env["LD_LIBRARY_PATH"]) if env.get("LD_LIBRARY_PATH") else "")
            tessdata = os.path.join(local, "usr", "share", "tesseract-ocr", "5", "tessdata")
            if os.path.isdir(tessdata):
                env["TESSDATA_PREFIX"] = tessdata
    return bin_path, env


def words_of(image):
    bin_path, env = tesseract()
    if not bin_path:
        return []
    o = subprocess.run(
        [bin_path, image, "stdout", "--psm", "6", "tsv"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, text=True, timeout=20,
    )
    if o.returncode != 0:
        return []
    rows = []
    lines = o.stdout.splitlines()
    if not lines:
        return []
    head = lines[0].split("\t")
    idx = {name: i for i, name in enumerate(head)}
    for line in lines[1:]:
        p = line.split("\t")
        if len(p) < 12:
            continue
        try:
            text = p[idx.get("text", 11)].strip()
            conf = float(p[idx.get("conf", 10)])
            if not text or conf < 35:
                continue
            rows.append({
                "text": text,
                "left": int(p[idx.get("left", 6)]),
                "top": int(p[idx.get("top", 7)]),
                "width": int(p[idx.get("width", 8)]),
                "height": int(p[idx.get("height", 9)]),
                "block": p[idx.get("block_num", 2)],
                "par": p[idx.get("par_num", 3)],
                "line": p[idx.get("line_num", 4)],
            })
        except (ValueError, IndexError):
            continue
    return rows


def line_groups(words):
    groups = {}
    for w in words:
        key = (w["block"], w["par"], w["line"])
        groups.setdefault(key, []).append(w)
    out = []
    for items in groups.values():
        items.sort(key=lambda w: w["left"])
        text = " ".join(w["text"] for w in items)
        x1 = min(w["left"] for w in items)
        y1 = min(w["top"] for w in items)
        x2 = max(w["left"] + w["width"] for w in items)
        y2 = max(w["top"] + w["height"] for w in items)
        out.append({"text": text, "bounds": [x1, y1, max(1, x2 - x1), max(1, y2 - y1)], "words": items})
    return out


def find(image, query, all_hits=False, ox=0, oy=0):
    q = " ".join(str(query or "").split()).lower()
    if not q or not os.path.isfile(image):
        return []
    words = words_of(image)
    hits = []
    for line in line_groups(words):
        low = line["text"].lower()
        if q == low or q in low:
            b = line["bounds"]
            hits.append({"text": line["text"], "role": "text", "match": "exact" if q == low or len(line["text"]) <= max(40, len(q) * 3) else "partial", "bounds": [b[0] + ox, b[1] + oy, b[2], b[3]]})
            continue
        # Words of the query sitting together on the line, even if OCR split punctuation.
        qwords = q.split()
        texts = [w["text"].lower() for w in line["words"]]
        for i in range(len(texts)):
            chunk = texts[i:i + len(qwords)]
            if chunk == qwords or q in " ".join(chunk):
                part = line["words"][i:i + len(qwords)]
                x1 = min(w["left"] for w in part)
                y1 = min(w["top"] for w in part)
                x2 = max(w["left"] + w["width"] for w in part)
                y2 = max(w["top"] + w["height"] for w in part)
                hits.append({"text": " ".join(w["text"] for w in part), "role": "text", "match": "exact", "bounds": [x1 + ox, y1 + oy, max(1, x2 - x1), max(1, y2 - y1)]})
                break
    # Dedup overlapping boxes.
    uniq = []
    for h in hits:
        if any(abs(h["bounds"][0] - u["bounds"][0]) < 8 and abs(h["bounds"][1] - u["bounds"][1]) < 8 for u in uniq):
            continue
        uniq.append(h)
    return uniq if all_hits else uniq[:1]


def screen_text(image, limit=40):
    lines = [g["text"] for g in line_groups(words_of(image)) if g["text"].strip()]
    return lines[:limit]


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("usage: ocr_find.py <image> <query> [all|lines] [ox oy]")
    image, query = sys.argv[1], sys.argv[2]
    mode = sys.argv[3] if len(sys.argv) > 3 else ""
    ox = int(sys.argv[4]) if len(sys.argv) > 4 else 0
    oy = int(sys.argv[5]) if len(sys.argv) > 5 else 0
    if mode == "lines":
        print(json.dumps(screen_text(image)))
    else:
        print(json.dumps(find(image, query, all_hits=(mode == "all"), ox=ox, oy=oy)))
