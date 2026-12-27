"""Temporary (#554): print the crashed thread of every macOS crash report."""

import collections
import json
import pathlib

seen: collections.Counter[str] = collections.Counter()
folders = [pathlib.Path.home() / "Library/Logs/DiagnosticReports"]
folders.append(pathlib.Path("/Library/Logs/DiagnosticReports"))
files = [p for d in folders if d.is_dir() for p in d.glob("*.ips")]
print(len(files), "crash reports")
for path in files:
    try:
        head, _, body = path.read_text(encoding="utf-8").partition("\n")
        data = json.loads(body)
        images = data["usedImages"]
        lines = [f"{data['procName']} {data['exception']} {data.get('termination')}"]
        for number, thread in enumerate(data["threads"]):
            lines.append(f" thread {number} {'CRASHED' if thread.get('triggered') else ''}")
            for frame in thread["frames"][:25]:
                image = images[frame["imageIndex"]].get("name", "?")
                lines.append(f"   {image} {frame.get('symbol', hex(frame['imageOffset']))}")
        seen["\n".join(lines)] += 1
    except Exception as exc:
        print(path.name, "unreadable:", repr(exc))
for text, count in seen.most_common(6):
    print(f"--- {count} time(s)\n{text}")
