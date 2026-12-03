# AI Exam Checker (prototype)

Scans an answer key and student papers with an Epson L3250. Ollama (`qwen3-vl:8b`) reads and checks the answers, then writes a PDF item analysis linked to the syllabus. Everything runs on this computer.

## One-time setup (Windows)

1. **Python 3.11 or newer**: install it from python.org. On the first installer screen, tick **"Add python.exe to PATH"**.
2. **Ollama**: install it from ollama.com. Then open Command Prompt and run:
   ```
   ollama pull qwen3-vl:8b
   ```
   This is about a 6 GB download.
3. **Scanner driver**: install the Epson L3250 driver and **Epson Scan 2** from Epson's support site. Connect the scanner by **USB**.
   To test it, open **Windows Fax and Scan**, then click New Scan. If a page scans there, the app can use the scanner too.
4. **Project packages**: open Command Prompt in this folder (type `cmd` in the Explorer address bar) and run:
   ```
   py -m venv .venv
   .venv\Scripts\activate
   pip install -r requirements.txt
   ```

## Running it

Make sure the Ollama app is running (llama icon in the system tray), then either **double-click `start.bat`**, or in Command Prompt:

```
.venv\Scripts\activate
streamlit run ui.py
```

The app opens in your web browser at http://localhost:8501. Keep the black Command Prompt window open while you use it; close it to stop the app.
The page only works on this computer and does not need the internet.

The sidebar shows whether the AI and the scanner are ready. If not, fix it and click **Check again**.

Two switches at the bottom of the sidebar:
- **Show AI live output**: while the AI works, a box shows what it is writing (its reasoning and its answer), with seconds and word count, so you can follow it even on a slow PC. The full text stays in **Last AI output** at the bottom of the page.
- **Let the AI think step by step when reading**: the AI reasons before reading the key or a paper, and you can watch that reasoning in the live output. It is slower, but may help with messy handwriting. The item analysis always thinks; turn that off with `ANALYSIS_THINK` in `config.py`.

1. **Home**: create a new exam, or open a saved one. The list shows how many papers each exam has.
2. **Answer key**: put the key face down on the glass and click **Scan page** (or upload a photo/scan).
   Add more pages with **Scan another page**, then click **Read key with AI**.
   Check the table: fix any answer, add accepted alternatives, choose the syllabus topic for each item, then click **Save key**.
3. **Check papers**: for each student, scan the page(s) and click **Check paper**. The scan is shown on the left and the results on the right.
   Items the AI was unsure about are highlighted. If the AI misread an answer, type what the student wrote in **Read as** and click **Re-check edited items**.
   To override a mark, tick or untick **Correct**. Check the name and section, then click **Save & next student**.
   The list of checked papers and scores is below. A paper saved by mistake can be removed there.
4. **Done scanning?** Click **Conduct item analysis**. The AI writes the analysis (a minute or more), then the results are shown with a **Download PDF** button.

Everything is saved as soon as you click Save, so you can close the app and continue later by opening the same exam.

### Terminal version

The old text-only version still works: `python app.py` (or `python app.py --no-scanner` to use image files).

## If scanning fails

1. Close **Epson ScanSmart**, **Epson Scan 2** and **Epson Event Manager** (also check the system tray). They can lock the scanner.
2. Turn the scanner off and on, and check that it scans in **Windows Fax and Scan**.
3. Run the diagnostic with a page on the glass:
   ```
   python scan_test.py           lists the scanner's settings and limits, then scans once with no settings changed
   python scan_test.py --each    scans once per setting the app changes, to find the one the scanner rejects
   python scan_test.py --app     scans exactly the way the app does
   ```
   Test images are saved as `scan_test_*.jpg`. Copy the whole output when asking for help.
4. You can always use **Upload** with a phone photo or a scan saved by Epson ScanSmart instead.

The app looks for a scanner with **"EPSON"** in its name (Windows sometimes keeps old printers in its scanner list).
For a different scanner, set `SCANNER_NAME` in `config.py`, or set it to `""` to use any scanner.

If the scanner refuses the app's settings, the app tries simpler ones by itself (no page size, then the scanner's defaults, then the Windows scan dialog). It remembers what worked until the app is restarted.

## Where things are saved

```
data\<exam name>\
   key.json                    answer key (answers, accepted alternatives, topic per item)
   scans\                      every scanned page
   students\001_ana_cruz.json  answers as read, correct/wrong, reason, checked by rule/AI/teacher, score
   item_analysis.json          numbers + AI write-up
   Item Analysis - <exam>.pdf  the report
```

## Files

| File | What it does |
|---|---|
| `ui.py` | The teacher's screens (Streamlit) |
| `start.bat` | Double-click to start the app |
| `scanner.py` | Controls the scanner through Windows WIA (no Epson software needed while the app runs) |
| `scan_test.py` | Scanner diagnostic |
| `ai.py` | The four Ollama prompts: read key, read paper, check answers, write item analysis |
| `grading.py` | Clear matches are checked by rules; unclear answers go to the AI |
| `analysis.py` | Difficulty index, discrimination index (upper/lower 27%), distractors, topic mastery |
| `report.py` | Builds the PDF |
| `exams.py` | Exam folders and JSON files (shared by `ui.py` and `app.py`) |
| `app.py` | Terminal version |
| `config.py` | Settings: model, scanner name, DPI, `AI_CHECK_ALL`, etc. |
| `syllabus.json` | Quarter 1 topics the items are linked to. Edit this for other quarters. |
| `.streamlit\config.toml` | Keeps the app local: only this PC can open it, no usage statistics are sent |

## Tips

- The first paper is slow because Ollama loads the model. After that it stays loaded for 30 minutes.
- With a GPU that has 8 GB or more of video memory, each paper takes seconds. On CPU only, expect 1–3 minutes per paper.
- To send every answer to the AI (not just the unclear ones), set `AI_CHECK_ALL = True` in `config.py`.
- To make the item analysis faster, set `ANALYSIS_THINK = False`.
- Handwriting reads best when students **write** the letter on a blank instead of circling it.
- Discrimination needs at least 4 students. Results are more meaningful with a full class (20 or more).
