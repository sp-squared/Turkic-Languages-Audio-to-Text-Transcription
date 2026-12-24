import argparse, json, os, shutil, subprocess, sys, tempfile, zlib

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "audio"))
import kazakh_to_bashkir_corrector as corrector_mod

WHISPER_BIN = os.path.expanduser("~/whisper.cpp/build/bin/whisper-cli")
WHISPER_MODEL = os.path.expanduser("~/whisper.cpp/models/ggml-small.bin")
def check_spelling(text):
    """Guess bak/kaz/kir from distinctive letters. Judges the text, not the audio."""
    t = text.lower()
    counts = {"bak": sum(t.count(c) for c in "ҙҡҫ"), "kaz": sum(t.count(c) for c in "құі")}
    if counts["bak"] != counts["kaz"]:
        best = max(counts, key=counts.get)
    elif not counts["bak"] and any(c in t for c in "ңөү"):
        best = "kir"
    else:
        best = "unknown"
    return {"predicted_language": best, "letter_counts": counts}

def main():
    p = argparse.ArgumentParser(description="whisper.cpp + Bashkir corrector + Turkic spelling check")
    p.add_argument("audio", help="Input audio file")
    p.add_argument("--language", default="kk", choices=["kk", "ky"])
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--no-correct", action="store_true")
    args = p.parse_args()

    out_dir = os.path.join(REPO_ROOT, "output")
    os.makedirs(out_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(args.audio))[0]

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as tmp:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", args.audio, "-ar", "16000", "-ac", "1", tmp.name], check=True)
        res = subprocess.run([WHISPER_BIN, "-m", WHISPER_MODEL, "-l", args.language, "-t", str(args.threads), "-f", tmp.name, "-nt", "-mc", "0"], capture_output=True, text=True, errors="replace", check=True)

    raw = " ".join(res.stdout.strip().split())
    orig_path = os.path.join(out_dir, f"{stem}_original.txt")
    with open(orig_path, "w", encoding="utf-8") as f:
        f.write(raw + "\n")
    print(f"Raw ({args.language}): {raw}")

    data = raw.encode("utf-8")
    if not data or len(data) / len(zlib.compress(data)) > 2.4:
        sys.exit("Empty or repetitive transcript; skipping correction and verification.")

    final_text = raw
    corr_path = None
    if args.language == "kk" and not args.no_correct:
        res_corr = corrector_mod.correct_orthography(raw)
        final_text = res_corr[0] if isinstance(res_corr, tuple) else str(res_corr)
        corr_path = os.path.join(out_dir, f"{stem}_corrected.txt")
        with open(corr_path, "w", encoding="utf-8") as f:
            f.write(final_text + "\n")
        print(f"Bashkir corrected: {final_text}")

    cls_res = check_spelling(raw)
    print(f"Spelling check: {cls_res}")

    meta = {
        "audio": os.path.basename(args.audio),
        "whisper_language": args.language,
        "raw_text": raw,
        "final_text": final_text,
        "verification": cls_res,
    }
    meta_path = os.path.join(out_dir, f"{stem}_meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)

    dl_dir = os.path.expanduser("~/storage/downloads/turkic_results")
    if os.path.isdir(os.path.expanduser("~/storage/downloads")):
        os.makedirs(dl_dir, exist_ok=True)
        for fp in (orig_path, corr_path, meta_path):
            if fp and os.path.exists(fp):
                shutil.copy2(fp, dl_dir)

if __name__ == "__main__":
    main()
