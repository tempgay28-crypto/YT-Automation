# Shorts Studio

Double-click `studio.bat`. A local page opens at http://127.0.0.1:5180. Everything (Python packages, speech model, fonts, videos) stays in this folder.

1. **Add a style**: paste a Reel/Short link. It is measured, Claude studies the frames, and the result is saved as `styles/<name>.json` (plain settings you can edit by hand).
2. **Make a video**: type a topic, paste an article, or paste a long video link/file to clip. Leave it empty to use what is trending. Pick style, model, effort.
3. **Collect it** from the page or `outputs/<date>_<topic>/`: `video.mp4`, `cover.jpg`, `post.txt` (title, caption, hashtags, credits, fact sources).
4. **Schedule**: choose a time and press "Add daily schedule". It uses Windows Task Scheduler. The PC must be on (or asleep and plugged in) and you signed in; a missed run starts when the PC is back. Logs: `data/scheduled_<id>.log`.
5. **Performance**: paste the link of a posted video. After 4 or more, the results steer which topics are picked.

Set your handle, region, language and niche once under "Page settings".

## Command line
```
studio learn "https://www.instagram.com/reel/..." --name "News Card"
studio make "topic, article link or video link" --style news-card --model opus
studio make --style news-card                      # trending topic
studio make "topic" --style one-word-cinematic --music song.mp3   # file in music/
studio stats "https://youtube.com/shorts/..." --explain
```

## How a video is made
research with web search (2+ sources per fact) -> find real footage -> Claude plans the cut from transcript and frames -> render -> Claude reviews the finished frames and re-edits once if needed. No AI voice or AI images are used.

## Good to know
- **Rights**: "Creative Commons only" is the default. "Any" also uses normal YouTube uploads; you need permission or a fair-use/fair-dealing case for those. Same for music.
- **Models** run on your Claude login (`claude -p`) and count towards its limits. Each video is about 4-6 Claude calls.
- **Song edits**: put `song.mp3` in `music/`, and its lyrics in `music/song.txt` so the on-screen words are spelled right. Without lyrics, a garbled transcript means no words are shown.
- **Speed**: speech recognition uses the NVIDIA card through libraries that DaVinci Resolve already installed (read in place). Without them it falls back to the CPU, which is much slower.
- **Speech model**: `large-v3-turbo` (good Hindi) is already in `models/`. On a PC without an NVIDIA card, set `"whisper_model": "small"` in `config.json` for speed.
- Code: `studio/make.py` (pipeline and prompts), `render.py` (editing), `style.py` (style learning), `stats.py`, `schedule.py`, `app.py` + `page.html`.
