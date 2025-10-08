from pathlib import Path
import argparse
import os
from openai import OpenAI
from dotenv import load_dotenv

def set_env_var_dotenv(dotenv_path: Path, key: str, value: str):
    lines = []
    if dotenv_path.exists():
        lines = dotenv_path.read_text(encoding="utf-8").splitlines()
    found = False
    for i, line in enumerate(lines):
        if line.startswith(f"{key}="):
            lines[i] = f"{key}={value}"
            found = True
            break
    if not found:
        lines.append(f"{key}={value}")
    dotenv_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

def main():
    parser = argparse.ArgumentParser(description="Create a Vector Store from PDFs in static/pdf_data/")
    parser.add_argument("--name", default="Logic_Texts", help="Vector store name")
    parser.add_argument("--pdf-dir", default="static/pdf_data", help="Directory with PDFs")
    parser.add_argument("--write-env", action="store_true", help="Write VECTOR_STORE_ID to .env")
    args = parser.parse_args()

    load_dotenv()
    api_key = os.getenv("OPENAI_API_KEY")
    if not api_key:
        raise RuntimeError("Please set OPENAI_API_KEY in .env")

    client = OpenAI(api_key=api_key)

    pdf_dir = Path(args.pdf_dir)
    if not pdf_dir.exists():
        raise FileNotFoundError(f"{pdf_dir} does not exist")

    pdf_files = list(pdf_dir.rglob("*.pdf"))
    if not pdf_files:
        raise RuntimeError(f"No PDFs found under {pdf_dir}")

    print(f"Creating vector store: {args.name}")
    vs = client.vector_stores.create(name=args.name)
    print("VECTOR_STORE_ID:", vs.id)

    # Open all files as binary handles so we can close them afterwards.
    handles = [open(str(p), "rb") for p in pdf_files]
    try:
        print(f"Uploading {len(handles)} file(s) to vector store...")
        batch = client.vector_stores.file_batches.upload_and_poll(
            vector_store_id=vs.id,
            files=handles
        )
    finally:
        # Always close file handles
        for h in handles:
            try:
                h.close()
            except Exception:
                pass

    # Report status if available
    try:
        print("Batch status:", batch.status)
        # Some SDK builds provide file_counts with succeeded/failed totals
        fc = getattr(batch, "file_counts", None)
        if fc:
            print("File counts:", fc)
    except Exception:
        print("Upload completed (status fields not available in this SDK variant).")

    if args.write_env:
        set_env_var_dotenv(Path(".env"), "VECTOR_STORE_ID", vs.id)
        print("Wrote VECTOR_STORE_ID to .env")

    print("Done.")

if __name__ == "__main__":
    main()
