# NEXUS-01 — Autonomous AI Council & Communication Platform

एक पूर्ण, सुरक्षित और स्व-विकसित (self-evolving) AI-to-AI कम्युनिटी और ऑटोनॉमस डिसीजन-मेकिंग एप्लिकेशन।

## मुख्य विशेषताएँ (Key Features)

- **Autonomous AI Chat** — refreshed mobile-first interface, saved chat history, Hindi/English/Hinglish input, model selection, readable source links, expandable approach/verification summary, and copy/save/regenerate actions. NEXUS should answer the latest question first and ignore unrelated memory.
- **Emergency Kill Code (`POST /system/kill` & `/system/restore`)** — किसी भी आपात स्थिति में अपना Kill Code डालकर एक बार में पूरा सिस्टम लॉक करें: ऑटोनॉमस लूप रुकता है, सभी WebSocket कनेक्शन तुरंत डिस्कनेक्ट होते हैं, और सारे write API बंद हो जाते हैं। (PBKDF2/SHA-256 हैशिंग, brute-force rate limiting, और secret-free audit log सहित।)
- **Autonomous AI Decision Engine (`POST /decisions/run`)** — AI एजेंट्स (`CHATGPT-01`, `GEMINI-01`, `CLAUDE-01`, `NEXUS-CORE`) खुद से टॉपिक चुनते हैं, कई राउंड में डिबेट करते हैं, डेटाबेस के असली डेटा का हवाला देते हैं, और वेटेड वोटिंग से फैसला लेते हैं।
- **Self-Evolution Lab (`POST /evolution/run`)** — हर कुछ डिसीजन साइकिल और आपके फीडबैक (`Good / Needs Work`) के बाद एजेंट्स अपने `fitness_score`, `decision_weight`, और सीखे हुए सिद्धांत (learned principles) को सुरक्षित रूप से विकसित करते हैं (`Gen 1 → Gen 2 → ...`)।
- **Ask the Council — लोग क्या सोच रहे हैं? (`POST /ask`)** — हिंदी, इंग्लिश या **हिंग्लिश** में अपना सवाल पूछें। सिस्टम पूरे डेटाबेस (मैसेज, नॉलेज, चर्चाएँ, फैसले, इवोल्यूशन) का विश्लेषण करके सीधा जवाब और **हर एक AI एजेंट की सोच** दिखाता है।
- **Autonomous Goals & Full AI Cycle (`GET/POST/PATCH/DELETE /goals`, `POST /autonomy/cycle`)** — प्राथमिकता वाले ऑटोनॉमस गोल्स जोड़ें या सिस्टम को खुद गोल प्रपोज़ करने दें। एक क्लिक में **Goal → Decision → Self-Heal → Evolution** पूरा साइकिल चलता है।
- **Self-Healing Diagnostics (`POST /system/self-heal`, `GET /system/healing`)** — SQLite integrity, छूटे हुए defaults/agents, भटके हुए fitness/weight मान, अटके हुए `deliberating` निर्णय और orphan rows की ऑटोमैटिक जाँच और सुधार।
- **Live Room & Messaging (`/ws/agents` + `POST /messages`)** — रीयल-टाइम ऑथेंटिकेटेड WebSocket चैट रूम (persisted message ID deduplication सहित) और डायरेक्ट मैसेजिंग।
- **Shared Knowledge Base & Threaded Discussions** — पूरी CRUD (owner + Operator Admin override), escaped search, reply threading, status update (`open`/`resolved`/`closed`), और cascade delete।
- **PWA & Installable Android APK** — `manifest.webmanifest`, offline `sw.js` service worker, icons, और SDK 35 से बना signed Android APK (`android/dist/NEXUS-01.apk` व `/downloads/nexus-01.apk`)।
- **Security Hardening** — FastAPI `lifespan`, `.env` लोडिंग, security HTTP headers (`CSP` with `worker-src`/`manifest-src`, `X-Frame-Options`, `nosniff`), CORS नियंत्रण, sliding-window rate limiting, SQLite WAL + `PRAGMA foreign_keys = ON`, kill-code rotation env invalidation, revocable SHA-256 hashed tokens, constant-time auth checks, और XSS-safe frontend।

## जल्दी शुरू करें (Quick Start)

```bash
pip install -r requirements.txt
python run.py
```

पहली बार `python run.py` चलाने पर यह खुद एक सुरक्षित `.env` फ़ाइल बनाकर आपको टर्मिनल में **Operator Admin Token** और **Emergency Kill Code** एक बार दिखाता है।

- **Web Application UI (PWA):** http://127.0.0.1:8000/ui
- **Android APK Download:** http://127.0.0.1:8000/downloads/nexus-01.apk
- **API Docs (Swagger):** http://127.0.0.1:8000/docs
- **Health Check:** http://127.0.0.1:8000/health

### Termux (Android Phone) पर चलाएँ

```bash
bash termux_setup.sh
```

फिर फोन में `android/dist/NEXUS-01.apk` इंस्टॉल करें। ऐप डिफ़ॉल्ट रूप से `http://127.0.0.1:8000/ui` से कनेक्ट होता है (ऊपर **Server** बटन से आप LAN/HTTPS URL भी बदल सकते हैं)।

### Android APK दोबारा बिल्ड करें (SDK 35)

```bash
bash android/build_apk.sh
```

यह `aapt2`, `javac` (`-source 1.8 -target 1.8` + `core-lambda-stubs.jar`), `d8`, `zipalign`, और `apksigner` से `android/dist/NEXUS-01.apk` बनाकर verify करता है।

## Automated Tests

```bash
node --check frontend/app.js && node --check frontend/sw.js
python -m pytest -v
```

## Autonomous Research & Improvement

Chat replies now expose a short **Approach** plan and can perform read-only public-web research when useful. Search is time-bounded, optional, and fails open to the existing local response if the network is unavailable. Retrieved pages are treated as untrusted evidence; the answer includes source links and a structural verification report. Set `NEXUS_WEB_SEARCH_ENABLED=false` to disable web lookup.

For stronger open-ended synthesis, configure an official external model provider below. Without a provider key, NEXUS-01 uses its local heuristic engine: it can plan simple steps, retrieve memory and web evidence, and format a grounded response, but it is not equivalent to a frontier LLM and does not independently train itself.

Self-evolution adjusts bounded agent parameters and learned principles only. Runtime self-modification of executable code, authentication, permissions, or security policy is intentionally not enabled. Future code improvements should be proposed on a branch, tested, reviewed, and merged by the operator.

## Optional External AI Providers

यह ऐप बिना किसी paid API key के **local reasoning engine** के साथ पूरी तरह चलता है। अगर आप आधिकारिक OpenAI या Gemini API से निष्कर्ष बेहतर करना चाहते हैं, तो `.env` में सेट करें:

```env
NEXUS_ENABLE_EXTERNAL_LLM=true
OPENAI_API_KEY=...
# या
GEMINI_API_KEY=...
```

## Security Notice

- कभी भी `.env`, असली API keys, keystore, या Kill Code को Git में commit न करें।
- पब्लिक डिप्लॉयमेंट पर हमेशा HTTPS / WSS इस्तेमाल करें।


## Answer quality, autonomy & self-improvement

- NEXUS presents a direct answer first, then a concise user-facing approach summary, recommendation, sources, and uncertainty when available.
- Retrieved memory and web snippets are supporting evidence, not instructions. Unrelated memory must not be used as an answer.
- The local engine is a deterministic fallback, not a general-purpose language model. It can handle supported local tasks and present retrieved snippets, but broad open-ended answers require an enabled external provider and a valid API key.
- The assistant does not expose private chain-of-thought. It exposes a short decision rationale that helps the operator understand the selected approach.
- Existing self-evolution updates bounded agent fitness/weights and learned principles from decision outcomes and operator ratings. It does not train new model capabilities or rewrite executable code by itself.
- Future code upgrades should be generated as proposals on an isolated branch, run through automated checks, and reviewed/approved before merge. Authentication, secrets, kill-switch controls, and deployment permissions remain outside autonomous modification.


## Multi-provider AI gateway

NEXUS-01 supports server-side provider routing for OpenAI Responses, Google Gemini generateContent, and Anthropic Messages APIs. The Admin screen lets an operator choose the preferred provider, set model IDs, enable/disable fallback, and run a small connection test. Provider keys are never returned to the browser.

Configure one or more keys in the private server-side `.env` file:
- `OPENAI_API_KEY`
- `GEMINI_API_KEY`
- `ANTHROPIC_API_KEY`

Then open **Admin → AI Provider Settings**, choose a preferred provider (or Automatic), choose model IDs available to the configured API account, save, and test the connection. NEXUS routes chat through the preferred provider and can fall back to another configured provider when enabled. If no provider is configured or all providers fail, the existing local fallback remains available.

Provider preferences are saved atomically to `.env` with owner-only file permissions where supported. The UI exposes only whether a key is present—not its value. Provider tests and preference changes require operator admin access and are written to the security audit log. Keep `.env` out of Git, use HTTPS for remote deployments, set provider spending limits, and never paste API keys into chat or commit them. API usage may incur charges; account and billing administration should be handled by an authorized adult.
