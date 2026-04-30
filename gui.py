import tkinter as tk
from tkinter import ttk, filedialog, scrolledtext
import threading
import queue
import os
import sys
from pathlib import Path

from cli import process_pdf_to_searchable, process_folder
from overlay import create_searchable_pdf_from_shards


class _QueueWriter:
    """Forwards print() output from the worker thread to the log queue."""
    def __init__(self, q):
        self._q = q

    def write(self, text):
        if text and text.strip():
            self._q.put(('log', text.rstrip()))

    def flush(self):
        pass


class App:
    def __init__(self, root):
        self.root = root
        self.root.title("Document AI → Searchable PDF")
        self.root.minsize(640, 520)
        self.root.columnconfigure(0, weight=1)
        self._queue = queue.Queue()
        self._file_ctx = None    # (file_num, total_files, filename)
        self._build_ui()
        self._load_env()
        self.root.after(100, self._check_queue)

    # ── UI construction ────────────────────────────────────────────────────

    def _build_ui(self):
        p = dict(padx=8, pady=4)

        # Mode
        mode_frame = ttk.LabelFrame(self.root, text="Mode")
        mode_frame.grid(row=0, column=0, sticky="ew", padx=10, pady=(10, 4))
        self._mode = tk.StringVar(value="full")
        for text, val in [
            ("Full pipeline (OCR + convert)", "full"),
            ("Folder (batch)", "folder"),
            ("Convert only (existing OCR results)", "convert"),
        ]:
            ttk.Radiobutton(mode_frame, text=text, variable=self._mode,
                            value=val, command=self._on_mode_change).pack(side="left", padx=10, pady=4)

        # Files
        files = ttk.LabelFrame(self.root, text="Files")
        files.grid(row=1, column=0, sticky="ew", padx=10, pady=(0, 4))
        files.columnconfigure(1, weight=1)

        self._input_label_var = tk.StringVar(value="Input PDF:")
        ttk.Label(files, textvariable=self._input_label_var).grid(row=0, column=0, sticky="w", **p)
        self._input_var = tk.StringVar()
        ttk.Entry(files, textvariable=self._input_var).grid(row=0, column=1, sticky="ew", **p)
        ttk.Button(files, text="Browse…", command=self._browse_input).grid(row=0, column=2, **p)

        self._output_label_var = tk.StringVar(value="Output PDF:")
        ttk.Label(files, textvariable=self._output_label_var).grid(row=1, column=0, sticky="w", **p)
        self._output_var = tk.StringVar()
        ttk.Entry(files, textvariable=self._output_var).grid(row=1, column=1, sticky="ew", **p)
        ttk.Button(files, text="Browse…", command=self._browse_output).grid(row=1, column=2, **p)

        # Config
        cfg = ttk.LabelFrame(self.root, text="Configuration")
        cfg.grid(row=2, column=0, sticky="ew", padx=10, pady=4)
        cfg.columnconfigure(1, weight=1)

        self._cfg = {}
        self._ocr_only_widgets = []  # widgets to disable in convert-only mode
        for i, (label, key, width, ocr_only) in enumerate([
            ("Project ID:",    "project_id",   30, True),
            ("Location:",      "location",     10, True),
            ("Processor ID:",  "processor_id", 30, True),
            ("GCS Input URI:", "gcs_input",    50, True),
            ("GCS Output URI:","gcs_output",   50, False),
            ("DPI:",           "dpi",          6,  False),
        ]):
            lbl = ttk.Label(cfg, text=label)
            lbl.grid(row=i, column=0, sticky="w", **p)
            var = tk.StringVar()
            ent = ttk.Entry(cfg, textvariable=var, width=width)
            ent.grid(row=i, column=1, sticky="ew", **p)
            self._cfg[key] = var
            if ocr_only:
                self._ocr_only_widgets.extend([lbl, ent])

        # Progress
        prog = ttk.LabelFrame(self.root, text="Progress")
        prog.grid(row=3, column=0, sticky="ew", padx=10, pady=4)
        prog.columnconfigure(0, weight=1)

        self._chunk_var = tk.StringVar(value="")
        self._chunk_label = ttk.Label(prog, textvariable=self._chunk_var, font=("", 10, "bold"))
        self._chunk_label.grid(row=0, column=0, sticky="w", **p)

        self._bar = ttk.Progressbar(prog, mode="determinate")
        self._bar.grid(row=1, column=0, sticky="ew", padx=8, pady=(0, 2))

        self._status_var = tk.StringVar(value="Ready")
        ttk.Label(prog, textvariable=self._status_var).grid(row=2, column=0, sticky="w", **p)

        # Log
        log_frame = ttk.LabelFrame(self.root, text="Log")
        log_frame.grid(row=4, column=0, sticky="nsew", padx=10, pady=4)
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)
        self.root.rowconfigure(4, weight=1)

        self._log = scrolledtext.ScrolledText(log_frame, height=12, wrap="word", state="normal")
        self._log.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)

        # Run button
        btn_row = ttk.Frame(self.root)
        btn_row.grid(row=5, column=0, sticky="e", padx=10, pady=(4, 10))
        self._run_btn = ttk.Button(btn_row, text="Run", command=self._run, width=12)
        self._run_btn.pack()

    # ── Mode switching ─────────────────────────────────────────────────────

    def _on_mode_change(self):
        mode = self._mode.get()
        state = "disabled" if mode == "convert" else "normal"
        for w in self._ocr_only_widgets:
            w.configure(state=state)
        if mode == "folder":
            self._input_label_var.set("Input Folder:")
            self._output_label_var.set("Output Folder:")
        else:
            self._input_label_var.set("Input PDF:")
            self._output_label_var.set("Output PDF:")

    # ── Env var defaults ───────────────────────────────────────────────────

    def _load_env(self):
        self._cfg["project_id"].set(os.environ.get("DOCAI_PROJECT_ID", ""))
        self._cfg["location"].set(os.environ.get("DOCAI_LOCATION", ""))
        self._cfg["processor_id"].set(os.environ.get("DOCAI_PROCESSOR_ID", ""))
        self._cfg["gcs_input"].set(os.environ.get("GCS_INPUT_URI", ""))
        self._cfg["gcs_output"].set(os.environ.get("GCS_OUTPUT_URI", ""))
        self._cfg["dpi"].set("300")

    # ── File dialogs ───────────────────────────────────────────────────────

    def _browse_input(self):
        if self._mode.get() == "folder":
            path = filedialog.askdirectory(title="Select input folder")
            if path:
                self._input_var.set(path)
                if not self._output_var.get():
                    self._output_var.set(str(Path(path).parent / (Path(path).name + "_searchable")))
        else:
            path = filedialog.askopenfilename(filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")])
            if path:
                self._input_var.set(path)
                stem = Path(path).stem
                self._output_var.set(str(Path(path).parent / f"{stem}_searchable.pdf"))

    def _browse_output(self):
        if self._mode.get() == "folder":
            path = filedialog.askdirectory(title="Select output folder")
        else:
            path = filedialog.asksaveasfilename(
                defaultextension=".pdf",
                filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
            )
        if path:
            self._output_var.set(path)

    # ── Run / worker ───────────────────────────────────────────────────────

    def _run(self):
        input_pdf = self._input_var.get().strip()
        output_pdf = self._output_var.get().strip()
        cfg = {k: v.get().strip() for k, v in self._cfg.items()}
        mode = self._mode.get()

        if not input_pdf or not output_pdf:
            self._append_log("Please select both input and output PDF paths.")
            return

        required = ("gcs_output",) if mode in ("convert", "large_convert") else \
                   ("project_id", "location", "processor_id", "gcs_input", "gcs_output")
        if not all(cfg[k] for k in required):
            self._append_log("Please fill in all required configuration fields.")
            return
        try:
            dpi = int(cfg["dpi"] or "300")
        except ValueError:
            self._append_log("DPI must be an integer.")
            return

        self._run_btn.config(state="disabled")
        self._log.delete("1.0", tk.END)
        self._file_ctx = None
        self._chunk_var.set("")
        self._bar.config(mode="determinate")
        self._bar['value'] = 0
        self._status_var.set("Starting…")

        threading.Thread(
            target=self._worker,
            args=(input_pdf, output_pdf, cfg, dpi, mode),
            daemon=True,
        ).start()

    def _worker(self, input_pdf, output_pdf, cfg, dpi, mode):
        old_stdout = sys.stdout
        sys.stdout = _QueueWriter(self._queue)
        try:
            if mode == "convert":
                create_searchable_pdf_from_shards(
                    pdf_path=Path(input_pdf),
                    docai_gcs_uri=cfg["gcs_output"],
                    output_pdf_path=Path(output_pdf),
                    dpi=dpi,
                    progress_callback=self._progress_callback,
                )
            elif mode == "folder":
                process_folder(
                    input_folder=input_pdf,
                    output_folder=output_pdf,
                    project_id=cfg["project_id"],
                    location=cfg["location"],
                    processor_id=cfg["processor_id"],
                    gcs_input_uri=cfg["gcs_input"],
                    gcs_output_uri=cfg["gcs_output"],
                    dpi=dpi,
                    progress_callback=self._progress_callback,
                )
            else:
                process_pdf_to_searchable(
                    pdf_path=input_pdf,
                    project_id=cfg["project_id"],
                    location=cfg["location"],
                    processor_id=cfg["processor_id"],
                    gcs_input_uri=cfg["gcs_input"],
                    gcs_output_uri=cfg["gcs_output"],
                    output_pdf_path=output_pdf,
                    dpi=dpi,
                    progress_callback=self._progress_callback,
                )
            self._queue.put(('done', True, None))
        except Exception as exc:
            self._queue.put(('done', False, str(exc)))
        finally:
            sys.stdout = old_stdout

    # ── Progress callback (called from worker thread) ──────────────────────

    def _status_prefix(self):
        parts = []
        if self._file_ctx:
            n, total, _ = self._file_ctx
            parts.append(f"File {n}/{total}")
        if self._chunk_ctx:
            n, total = self._chunk_ctx
            parts.append(f"Chunk {n}/{total}")
        return (" — ".join(parts) + " — ") if parts else ""

    def _bold_label(self):
        """Compose the bold progress label from current file + chunk context."""
        if self._file_ctx:
            n, total, name = self._file_ctx
            text = f"File {n}/{total}: {name}"
            if self._chunk_ctx:
                cn, ct = self._chunk_ctx
                text += f"  •  Chunk {cn}/{ct}"
            return text
        if self._chunk_ctx:
            n, total = self._chunk_ctx
            return f"Chunk {n}/{total}"
        return ""

    def _progress_callback(self, event, *args):
        pfx = self._status_prefix()

        # ── Folder-level events ───────────────────────────────────────────
        if event == 'folder_start':
            total = args[0]
            self._queue.put(('status', f"Starting batch: {total} PDF file(s)…"))

        elif event == 'file_start':
            file_num, total, filename = args
            self._file_ctx = (file_num, total, filename)
            self._chunk_ctx = None
            pct = (file_num - 1) / total * 100
            self._queue.put(('primary_bar', pct, self._bold_label()))
            self._queue.put(('status', f"File {file_num}/{total}: {filename}"))

        elif event == 'file_done':
            file_num, total, filename = args
            pct = file_num / total * 100
            self._queue.put(('primary_bar', pct, self._bold_label()))

        elif event == 'file_error':
            file_num, total, filename, error = args
            pct = file_num / total * 100
            self._queue.put(('primary_bar', pct, f"File {file_num}/{total}: ERROR — {filename}"))
            self._queue.put(('status', f"Error: {error}"))

        # ── Phase events (upload / OCR / overlay) ─────────────────────────
        elif event == 'upload_start':
            self._queue.put(('status', f"{pfx}Uploading to GCS…"))
        elif event == 'ocr_start':
            self._queue.put(('status', f"{pfx}OCR: WAITING…"))
        elif event == 'ocr_state':
            state, elapsed = args
            mins, secs = divmod(elapsed, 60)
            self._queue.put(('status', f"{pfx}OCR: {state}  {mins:02d}:{secs:02d}"))
        elif event == 'overlay_start':
            self._queue.put(('status', f"{pfx}Building PDF (0/{args[0]} pages)"))
        elif event == 'page':
            current, total = args
            self._queue.put(('status', f"{pfx}Building PDF: page {current}/{total}"))
        elif event == 'merge':
            self._queue.put(('status', f"{pfx}Merging pages…"))

    # ── Queue consumer (main thread, called via root.after) ───────────────

    def _check_queue(self):
        while True:
            try:
                msg = self._queue.get_nowait()
            except queue.Empty:
                break

            kind = msg[0]
            if kind == 'log':
                self._append_log(msg[1])
            elif kind == 'status':
                self._status_var.set(msg[1])
            elif kind == 'primary_bar':
                pct, label = msg[1], msg[2]
                self._chunk_var.set(label)
                if pct is not None:
                    self._bar.config(mode='determinate')
                    self._bar['value'] = pct
            elif kind == 'done':
                self._bar.stop()
                self._run_btn.config(state='normal')
                if msg[1]:
                    self._bar.config(mode='determinate')
                    self._bar['value'] = 100
                    self._chunk_var.set("")
                    self._status_var.set("Done!")
                else:
                    self._status_var.set(f"Error: {msg[2]}")
                    self._append_log(f"ERROR: {msg[2]}")

        self.root.after(100, self._check_queue)

    # ── Helpers ────────────────────────────────────────────────────────────

    def _append_log(self, text):
        self._log.insert(tk.END, text + "\n")
        self._log.see(tk.END)


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
