# Clip Desk

Clip Desk turns a long video into vertical clips. Give it a link or a file: it finds moments that make sense on their own, adds a title and captions, and puts them in a queue where a person approves, rejects or edits each one.

![Clip page: preview, AI reason and editor](docs/clip.png)

## How it works

```
video → loudness and motion → speech to text → rules and an AI reader pick candidates → AI editor → exact edges → shortlist → ffmpeg → review
```

1. **Signals.** ffmpeg and NumPy measure loudness and motion for every second of the video.
2. **Speech to text.** Whisper returns every word with its time.
3. **Candidates.** Plain Python rules build passages of 11 to 90 seconds from whole phrases and score them. They know where it is loud and lively, but not where a story begins.
4. **AI editor.** First a language model reads the transcript in order and points at whole stories the rules may have cut in half. Then separate, stricter requests score every candidate twice from 0 to 5 and write a title. For the winners, one more request sets the exact first and last line.
5. **Render.** One ffmpeg command per clip cuts silent pauses, builds the 1080×1920 frame and adds the title and captions.
6. **Review.** The website shows why the AI chose the moment. You can fix the title, edges, captions and frame, and the clip is rendered again.

## Decisions worth a look

- **The AI has to prove its score.** Models praise weak clips. For a high score the model must quote the setup and the payoff word for word, and [`evidence_score`](clipper/editorial.py) checks in code that both quotes are in the transcript and in the right order. If not, the clip is rejected.
- **An edit during a render is not lost.** Every edit raises the clip's revision. A render that finishes late with an old revision is ignored, see [`render_clip`](app/worker.py).
- **Tested on a real 30-minute stream.** The first version gave three clips in one run and none in the next. Two causes: the rules cut stories in half, and the model gave the same text 4 once and 2 the next time, depending on its neighbours. Now the AI also reads the text in order, and every candidate is scored in two rounds with a different order. The best story was then found in both check runs. The weaker extra clips still vary, which is one reason a person approves every clip.
- **Corrected captions survive new edges.** Captions are mapped through the source timeline when the cut changes, see [`move_cues`](clipper/layout.py).
- **Any OpenAI-compatible AI server.** Groq in the cloud, or a local model. Rate limits are waited out, if one row of the answer is broken, only that row is asked again, and finished speech chunks are cached.

## Run it

You need Python 3.11+ and ffmpeg.

```bash
python -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
.venv/bin/python run.py
```

Open http://localhost:8000. The example settings start in **test mode**: no key is needed, the speech is made up and every candidate is accepted, so you can click through the whole app.

For real results set `MOCK_AI=0` and `AI_API_KEY` in `.env`. To recognise speech on your own computer instead, install `requirements-local.txt` and set `WHISPER_BACKEND=local`.

Without the website: `python -m clipper video.mp4 out/`

## Tests

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m unittest
```

One test file covers the rules and the checks on AI answers. The other drives the whole app: upload, worker, review, edit, new render.

## Limits

- One worker does one job at a time.
- Moments without speech are used only when a vision model is set.
- The candidate rules know reaction words in English, Ukrainian and Russian. Other languages work, but with fewer hints.
- Process only videos you have the right to use.

## Who did what

A project by Nazar Dubil, made together with his brother.

- **Nazar** designed most of the logic: what a clip has to be checked for, which signals and AI models look at sound, speech and picture, and how data moves between the steps. It builds on his earlier tool that cut clips from long YouTube videos.
- **The process** was a draft of the logic, then a plan from an AI assistant, then several rounds of correcting that plan before any code.
- **The code** was written with Claude Code. Part of that work was run by his brother.

Python · FastAPI · SQLite · Whisper · LLM · ffmpeg · Pillow
