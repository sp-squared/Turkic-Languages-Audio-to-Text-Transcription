import argparse, json, os, pickle, shutil, subprocess, sys, tempfile
import numpy as np
import requests

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "audio"))
import kazakh_to_bashkir_corrector as corrector_mod

WHISPER_BIN = os.path.expanduser("~/whisper.cpp/build/bin/whisper-cli")
WHISPER_MODEL = os.path.expanduser("~/whisper.cpp/models/ggml-base.bin")
CLASSIFIER_PATH = os.path.join(REPO_ROOT, "project", "training_data", "turkic_classifier.pkl")
OLLAMA_URL = "http://localhost:11434/api/embed"
EMBED_MODEL = "nomic-embed-text"

def classify_text(text: str):
    try:
        import sklearn
    except ImportError:
        return {"status": "skipped (sklearn unavailable on Android)"}
    if not os.path.exists(CLASSIFIER_PATH):
        return {"error": "turkic_classifier.pkl not found"}
    with open(CLASSIFIER_PATH, "rb") as f:
        obj = pickle.load(f)
    if isinstance(obj, dict):
        vec = obj.get("vectorizer") or obj.get("tfidf")
        clf = obj.get("classifier") or obj.get("model")
        X = vec.transform([text]) if vec is not None else [text]
    else:
        clf = obj
        X = [text]
    pred = str(clf.predict(X)[0])
    probs = {}
    if hasattr(clf, "predict_proba") and hasattr(clf, "classes_"):
        p = clf.predict_proba(X)[0]
        probs = {str(c): round(float(v), 4) for c, v in zip(clf.classes_, p)}
    return {"predicted_language": pred, "probabilities": probs}

def embed_text(text: str) -> np.ndarray:
    resp = requests.post(
        OLLAMA_URL,
        json={"model": EMBED_MODEL, "input": [text]},
        timeout=120,
    )
    resp.raise_for_status()
    return np.array(resp.json()["embeddings"][0], dtype=np.float32)

def main():
    p = argparse.ArgumentParser(description="whisper.cpp + Bashkir corrector + classifier + Ollama embedder")
    p.add_argument("audio", help="Input audio file")
    p.add_argument("--language", default="kk", choices=["kk", "ky"])
    p.add_argument("--threads", type=int, default=4)
    p.add_argument("--no-correct", action="store_true")
    p.add_argument("--skip-embed", action="store_true")
    args = p.parse_args()

    out_dir = os.path.join(REPO_ROOT, "output")
    os.makedirs(out_dir, exist_ok=True)
    stem = os.path.splitext(os.path.basename(args.audio))[0]

    with tempfile.NamedTemporaryFile(suffix=".wav", delete=True) as tmp:
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", args.audio, "-ar", "16000", "-ac", "1", tmp.name], check=True)
        res = subprocess.run([WHISPER_BIN, "-m", WHISPER_MODEL, "-l", args.language, "-t", str(args.threads), "-f", tmp.name, "-nt"], capture_output=True, text=True, check=True)

    raw = " ".join(res.stdout.strip().split())
    orig_path = os.path.join(out_dir, f"{stem}_original.txt")
    with open(orig_path, "w", encoding="utf-8") as f:
        f.write(raw + "\n")
    print(f"Raw ({args.language}): {raw}")

    final_text = raw
    corr_path = None
    if args.language == "kk" and not args.no_correct:
        res_corr = corrector_mod.correct_orthography(raw)
        final_text = res_corr[0] if isinstance(res_corr, tuple) else str(res_corr)
        corr_path = os.path.join(out_dir, f"{stem}_corrected.txt")
        with open(corr_path, "w", encoding="utf-8") as f:
            f.write(final_text + "\n")
        print(f"Bashkir corrected: {final_text}")

    cls_res = classify_text(final_text)
    print(f"Classifier: {cls_res}")

    emb_path = None
    emb_shape = None
    if not args.skip_embed:
        vec = embed_text(final_text)
        emb_shape = list(vec.shape)
        emb_path = os.path.join(out_dir, f"{stem}_embedding.npy")
        np.save(emb_path, vec)
        print(f"Saved embedding: {emb_path} {vec.shape}")

    meta = {
        "audio": os.path.basename(args.audio),
        "whisper_language": args.language,
        "raw_text": raw,
        "final_text": final_text,
        "classification": cls_res,
        "embed_model": EMBED_MODEL if not args.skip_embed else None,
        "embedding_shape": emb_shape,
    }
    meta_path = os.path.join(out_dir, f"{stem}_meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2, ensure_ascii=False)

    dl_dir = os.path.expanduser("~/storage/downloads/turkic_results")
    if os.path.isdir(os.path.expanduser("~/storage/downloads")):
        os.makedirs(dl_dir, exist_ok=True)
        for fp in (orig_path, corr_path, emb_path, meta_path):
            if fp and os.path.exists(fp):
                shutil.copy2(fp, dl_dir)

if __name__ == "__main__":
    main()
