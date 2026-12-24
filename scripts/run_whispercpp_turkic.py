import argparse, json, os, shutil, subprocess, sys, tempfile, zlib
import numpy as np
import requests

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO_ROOT, "audio"))
import kazakh_to_bashkir_corrector as corrector_mod

WHISPER_BIN = os.path.expanduser("~/whisper.cpp/build/bin/whisper-cli")
WHISPER_MODEL = os.path.expanduser("~/whisper.cpp/models/ggml-small.bin")
CENTROID_CACHE = os.path.join(REPO_ROOT, "project", "training_data", "turkic_ollama_centroids.npz")
OLLAMA_URL = "http://localhost:11434/api/embed"
EMBED_MODEL = "nomic-embed-text"

ANCHORS = {
    "bak": [
        "Был ҡашмау ҡойруҡ менән кепкә, ғамының башҡорт традицион елалыҡ сегеүҙәре менән биҙәлгән.",
        "Минең исемем Айҙар. Мин башҡорт телен өйрәнәм һәм туған телемдә һөйләшәм.",
        "Бөгөн көн бик матур, ҡояш яҡтырта һәм йылы ел иҫә.",
    ],
    "kaz": [
        "Менің атым Айдар. Мен қазақ тілін үйренемін және ана тілімде сөйлеймін.",
        "Бүгін ауа райы өте тамаша, күн жарқырап тұр және жылы жел соғып тұр.",
        "Қазақстан Республикасының мәдениеті мен дәстүрлері өте бай.",
    ],
    "kir": [
        "Менин атым Айдар. Мен кыргыз тилин үйрөнөм жана эне тилимде сүйлөйм.",
        "Бүгүн аба ырайы абдан сонун, күн жаркырап турат жана жылуу жел согуп турат.",
        "Кыргыз Республикасынын маданияты жана салттары абдан бай.",
    ],
}

def embed_batch(texts):
    resp = requests.post(
        OLLAMA_URL,
        json={"model": EMBED_MODEL, "input": texts},
        timeout=120,
    )
    resp.raise_for_status()
    vecs = np.array(resp.json()["embeddings"], dtype=np.float32)
    norms = np.linalg.norm(vecs, axis=1, keepdims=True)
    return vecs / np.maximum(norms, 1e-12)

def get_centroids():
    if os.path.exists(CENTROID_CACHE):
        data = np.load(CENTROID_CACHE)
        return {k: data[k] for k in data.files}
    os.makedirs(os.path.dirname(CENTROID_CACHE), exist_ok=True)
    centroids = {}
    for lang, sents in ANCHORS.items():
        vecs = embed_batch(sents)
        c = vecs.mean(axis=0)
        centroids[lang] = c / max(float(np.linalg.norm(c)), 1e-12)
    np.savez(CENTROID_CACHE, **centroids)
    return centroids

def verify_language_numpy(vec: np.ndarray):
    centroids = get_centroids()
    sims = {lang: round(float(np.dot(vec, c)), 4) for lang, c in centroids.items()}
    langs = list(sims.keys())
    logits = np.array([sims[l] * 10.0 for l in langs], dtype=np.float32)
    exp_l = np.exp(logits - np.max(logits))
    probs = exp_l / exp_l.sum()
    prob_map = {l: round(float(p), 4) for l, p in zip(langs, probs)}
    best = max(sims, key=sims.get)
    return {
        "predicted_language": best,
        "cosine_similarity": sims,
        "confidence": prob_map,
    }

def main():
    p = argparse.ArgumentParser(description="whisper.cpp + Bashkir corrector + NumPy/Ollama Turkic verifier")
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

    vec = embed_batch([final_text])[0]
    emb_path = os.path.join(out_dir, f"{stem}_embedding.npy")
    np.save(emb_path, vec)
    print(f"Saved embedding: {emb_path} {vec.shape}")

    cls_res = verify_language_numpy(vec)
    print(f"Language verification (NumPy + Ollama): {cls_res}")

    meta = {
        "audio": os.path.basename(args.audio),
        "whisper_language": args.language,
        "raw_text": raw,
        "final_text": final_text,
        "verification": cls_res,
        "embed_model": EMBED_MODEL,
        "embedding_shape": list(vec.shape),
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
