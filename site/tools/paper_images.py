"""Prepare question-paper photos for subjects/<slug>/papers/img/ (needs ImageMagick; run locally, commit the .webp files).

  python3 site/tools/paper_images.py <slug> <paper id> <photo>[@WxH+X+Y][@rot90] ...

Look at every photo at full size first: names, USNs and handwriting must be cropped out or painted over in the source copy.
The crop is in pixels of the upright photo. All metadata is removed. Prints the "images" list for the paper's header."""
import datetime, json, os, subprocess, sys
slug, pid, photos = sys.argv[1], sys.argv[2], sys.argv[3:]
out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "subjects", slug, "papers", "img")
os.makedirs(out, exist_ok=True)
res = []
for i, a in enumerate(photos, 1):
    src, *ops = a.split("@"); src, ops = (a, []) if os.path.exists(a) else (src, ops)
    cmd = ["magick", src, "-auto-orient"]
    for o in ops: cmd += ["-rotate", o[3:]] if o.startswith("rot") else ["-crop", o, "+repage"]
    dst = os.path.join(out, f"{pid}-p{i}.webp")
    for q in (74, 60, 46):
        subprocess.run(cmd + ["-resize", "1500x1700>", "-strip", "-quality", str(q), dst], check=True)
        if os.path.getsize(dst) < 330_000: break
    w, h = subprocess.run(["magick", "identify", "-format", "%w %h", dst], capture_output=True, text=True, check=True).stdout.split()
    res.append({"file": os.path.basename(dst), "w": int(w), "h": int(h), "screened": str(datetime.date.today())})
print(json.dumps(res))
