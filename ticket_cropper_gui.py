#!/usr/bin/env python3
"""Small Windows GUI for batch-cropping scanned tickets."""

from __future__ import annotations

import os
import queue
import threading
import time
from pathlib import Path
from tkinter import BooleanVar, StringVar, Text, Tk, filedialog, messagebox
from tkinter import ttk

from crop_tickets import CropOptions, CropResult, run_batch, summarize_results


class TicketCropperApp(Tk):
    def __init__(self) -> None:
        super().__init__()
        self.title("Ticket Cropper")
        self.geometry("780x560")
        self.minsize(720, 500)

        self.input_var = StringVar()
        self.output_var = StringVar(value=str(Path.cwd() / "cropped_tickets"))
        self.pattern_var = StringVar(value="*")
        self.padding_var = StringVar(value="0.00")
        self.recursive_var = BooleanVar(value=False)
        self.mirror_structure_var = BooleanVar(value=True)
        self.debug_var = BooleanVar(value=False)
        self.overwrite_var = BooleanVar(value=False)
        self.deskew_var = BooleanVar(value=True)
        self.status_var = StringVar(value="Choose a scan folder and output folder.")

        self.events: queue.Queue[tuple[str, object]] = queue.Queue()
        self.worker: threading.Thread | None = None

        self._build_ui()

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)

        main = ttk.Frame(self, padding=18)
        main.grid(row=0, column=0, sticky="nsew")
        main.columnconfigure(1, weight=1)

        ttk.Label(main, text="Scan folder").grid(row=0, column=0, sticky="w", pady=(0, 8))
        input_entry = ttk.Entry(main, textvariable=self.input_var)
        input_entry.grid(row=0, column=1, sticky="ew", padx=(10, 8), pady=(0, 8))
        ttk.Button(main, text="Browse...", command=self.browse_input).grid(row=0, column=2, pady=(0, 8))

        ttk.Label(main, text="Output folder").grid(row=1, column=0, sticky="w", pady=(0, 12))
        output_entry = ttk.Entry(main, textvariable=self.output_var)
        output_entry.grid(row=1, column=1, sticky="ew", padx=(10, 8), pady=(0, 12))
        ttk.Button(main, text="Browse...", command=self.browse_output).grid(row=1, column=2, pady=(0, 12))

        options = ttk.LabelFrame(main, text="Options", padding=12)
        options.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(0, 14))
        for index in range(6):
            options.columnconfigure(index, weight=1)

        ttk.Label(options, text="File pattern").grid(row=0, column=0, sticky="w")
        ttk.Entry(options, textvariable=self.pattern_var, width=12).grid(row=0, column=1, sticky="w", padx=(8, 18))

        ttk.Label(options, text="Padding").grid(row=0, column=2, sticky="w")
        ttk.Spinbox(
            options,
            from_=0.0,
            to=0.3,
            increment=0.01,
            textvariable=self.padding_var,
            width=8,
            format="%.2f",
        ).grid(row=0, column=3, sticky="w", padx=(8, 18))

        ttk.Checkbutton(options, text="Include subfolders", variable=self.recursive_var).grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(10, 0)
        )
        ttk.Checkbutton(options, text="Deskew crooked scans", variable=self.deskew_var).grid(
            row=1, column=2, columnspan=2, sticky="w", pady=(10, 0)
        )
        ttk.Checkbutton(options, text="Save debug previews", variable=self.debug_var).grid(
            row=1, column=4, sticky="w", pady=(10, 0)
        )
        ttk.Checkbutton(options, text="Overwrite output", variable=self.overwrite_var).grid(
            row=1, column=5, sticky="w", pady=(10, 0)
        )
        ttk.Checkbutton(options, text="Mirror folder structure", variable=self.mirror_structure_var).grid(
            row=2, column=0, columnspan=3, sticky="w", pady=(10, 0)
        )

        actions = ttk.Frame(main)
        actions.grid(row=3, column=0, columnspan=3, sticky="ew", pady=(0, 12))
        actions.columnconfigure(0, weight=1)

        self.start_button = ttk.Button(actions, text="Start Cropping", command=self.start_crop)
        self.start_button.grid(row=0, column=1, sticky="e", padx=(0, 8))
        self.open_button = ttk.Button(actions, text="Open Output Folder", command=self.open_output_folder)
        self.open_button.grid(row=0, column=2, sticky="e")

        self.progress = ttk.Progressbar(main, mode="determinate")
        self.progress.grid(row=4, column=0, columnspan=3, sticky="ew", pady=(0, 8))
        ttk.Label(main, textvariable=self.status_var).grid(row=5, column=0, columnspan=3, sticky="w")

        log_frame = ttk.Frame(self, padding=(18, 0, 18, 18))
        log_frame.grid(row=2, column=0, sticky="nsew")
        log_frame.columnconfigure(0, weight=1)
        log_frame.rowconfigure(0, weight=1)

        self.log = Text(log_frame, height=12, wrap="word", state="disabled")
        self.log.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=self.log.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=scrollbar.set)

    def browse_input(self) -> None:
        selected = filedialog.askdirectory(title="Choose scanned ticket folder")
        if not selected:
            return

        self.input_var.set(selected)
        current_output = self.output_var.get().strip()
        if not current_output or current_output == str(Path.cwd() / "cropped_tickets"):
            self.output_var.set(str(Path(selected) / "cropped_tickets"))

    def browse_output(self) -> None:
        selected = filedialog.askdirectory(title="Choose output folder")
        if selected:
            self.output_var.set(selected)

    def start_crop(self) -> None:
        if self.worker and self.worker.is_alive():
            return

        try:
            options = self._read_options()
        except ValueError as exc:
            messagebox.showerror("Check settings", str(exc))
            return

        self._clear_log()
        self._append_log(f"Input: {options.input}")
        self._append_log(f"Output: {options.output}")
        if options.mirror_structure:
            self._append_log(f"Mirror folder: {options.output / options.input.name}")
        self._append_log("Starting batch crop...")
        self.progress.configure(value=0, maximum=1)
        self.status_var.set("Cropping in progress...")
        self.start_button.configure(state="disabled")

        self.worker = threading.Thread(target=self._run_worker, args=(options,), daemon=True)
        self.worker.start()
        self.after(100, self._poll_events)

    def _read_options(self) -> CropOptions:
        input_text = self.input_var.get().strip()
        output_text = self.output_var.get().strip()
        pattern = self.pattern_var.get().strip() or "*"

        if not input_text:
            raise ValueError("Choose the scan folder first.")
        if not output_text:
            raise ValueError("Choose the output folder first.")

        input_path = Path(input_text)
        output_path = Path(output_text)

        try:
            padding = float(self.padding_var.get())
        except ValueError as exc:
            raise ValueError("Padding must be a number, such as 0.07.") from exc

        return CropOptions(
            input=input_path,
            output=output_path,
            pattern=pattern,
            recursive=self.recursive_var.get(),
            mirror_structure=self.mirror_structure_var.get(),
            padding=padding,
            debug=self.debug_var.get(),
            overwrite=self.overwrite_var.get(),
            max_deskew=8.0 if self.deskew_var.get() else 0.0,
        )

    def _run_worker(self, options: CropOptions) -> None:
        start = time.perf_counter()

        def progress(index: int, total: int, source: Path, result: CropResult) -> None:
            self.events.put(("progress", (index, total, source, result)))

        try:
            results = run_batch(options, progress_callback=progress)
        except Exception as exc:  # pragma: no cover - surfaced to user in GUI
            self.events.put(("error", str(exc)))
            return

        elapsed = time.perf_counter() - start
        self.events.put(("done", (results, elapsed, options.output)))

    def _poll_events(self) -> None:
        while True:
            try:
                kind, payload = self.events.get_nowait()
            except queue.Empty:
                break

            if kind == "progress":
                index, total, source, result = payload  # type: ignore[misc]
                self.progress.configure(maximum=total, value=index)
                self.status_var.set(f"Processed {index} of {total}")
                angle = f", deskew {result.angle_degrees:+.2f} deg" if result.angle_degrees else ""
                self._append_log(f"[{index}/{total}] {Path(source).name}: {result.status}{angle}")
                if result.status != "ok":
                    self._append_log(f"  {result.message}")
            elif kind == "done":
                results, elapsed, output = payload  # type: ignore[misc]
                summary = summarize_results(results)
                self.status_var.set(
                    "Done: "
                    f"{summary['ok']} cropped, "
                    f"{summary['skipped']} skipped, "
                    f"{summary['error']} errors"
                )
                self._append_log("")
                self._append_log(
                    "Finished in "
                    f"{elapsed:.1f}s. Report saved to {Path(output) / 'crop_report.json'}"
                )
                self.start_button.configure(state="normal")
            elif kind == "error":
                self.status_var.set("Could not complete the batch.")
                self._append_log("")
                self._append_log(f"Error: {payload}")
                self.start_button.configure(state="normal")
                messagebox.showerror("Batch crop failed", str(payload))

        if self.worker and self.worker.is_alive():
            self.after(100, self._poll_events)

    def open_output_folder(self) -> None:
        output = Path(self.output_var.get().strip())
        try:
            output.mkdir(parents=True, exist_ok=True)
            os.startfile(output)
        except Exception as exc:  # pragma: no cover - OS integration
            messagebox.showerror("Could not open folder", str(exc))

    def _append_log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _clear_log(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")


def main() -> int:
    app = TicketCropperApp()
    app.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
