# Agent Radar

[Türkçe](#türkçe) · [English](#english)

---

## Türkçe

Windows 10/11 için yerel, **salt okunur** bir bildirim alanı (tray) uygulaması: bilgisayarında çalışan yapay zeka ajanlarını (Hermes, Claude Code, Codex, Antigravity, Claude masaüstü) tek yerde gösterir. Sunucu açmaz, telemetri göndermez, model çağırmaz.

### Ne gösterir?
- **Görev takibi** (süreç değil): açık bir uygulama = çalışan ajan değildir.
- Durumlar: **çalışıyor · seni bekliyor · boşta · bitti · hata · bilinmiyor**. Veri yetmiyorsa tahmin etmez, "bilinmiyor" der. 10 dakikadan uzun süre etkinlik yoksa "çalışıyor" gösterilmez (boşta).
- **Aktif süre** (gerçekten çalışılan, ardışık olaylar arası ≤5 dk boşluklar toplanır) ile **oturum süresi** (oturumun açık kaldığı süre) ayrıdır; son etkinlik zamanı her satırdadır.
- Panel sırası: Seni bekleyenler → Aktif işler → Son bitenler → Kuyruklar (eklenti) → Kotalar → Yaklaşan zamanlanmış işler → Boştaki uygulamalar (kapalı gelir).
- Tray simgesi her zaman vardır; rengi genel durum (yeşil çalışıyor, sarı seni bekliyor, kırmızı hata, gri sakin), üstünde sayı rozeti. Sol tık paneli açar/kapar. Sağ tık menüsü: yüzen adayı göster/gizle, bildirimleri sustur, gizlilik modu (başlıkları gizler), başlangıçta çalıştır, çıkış.
- Yüzen ada: görev çubuğunun üstünde küçük siyah hap, sürüklenebilir; tıklayınca panele dönüşür. Gizliyken de bildirimler aynı biçimde belirir (ada kısa süre görünür, bildirime genişler, geri toplanıp kaybolur).
- Esc veya pencere dışına tıklama paneli kapatır (📌 ile sabitlenmediyse). Satıra tıklamak ilgili klasörü açar.

### Kurulum
```bat
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m agent_radar            :: tray uygulaması
.venv\Scripts\python -m agent_radar --snapshot :: UI olmadan JSON çıktı
.venv\Scripts\python -m agent_radar --demo     :: uydurma verilerle (ekran görüntüsü için)
.venv\Scripts\python -m pytest -q              :: testler
```
Konsolsuz başlatma: `run_hidden.vbs` (çift tıkla) ya da `.venv\Scripts\pythonw.exe run_radar.pyw`. "Başlangıçta çalıştır" menü öğesi `HKCU\...\Run` altına bu başlatıcıyı yazar. WebView2 çalışma zamanı gerekir (Windows 11'de hazır gelir).

### Ayarlar ve günlük
`%APPDATA%\agent-radar\config.json` (menüden yönetilir), günlük: `%APPDATA%\agent-radar\agent-radar.log`.

Eklenti (kişisel kuyruk) örneği:
```json
"plugins": {"pixel_queue": {"enabled": true, "path": "C:/yol/queue.json"}}
```

### Veri kaynakları (hepsi salt okunur)
Hermes `state.db` (SQLite `mode=ro`) ve `cron/jobs.json`; `~/.claude/projects/*/*.jsonl`; `~/.codex/sessions/**/rollout-*.jsonl`; Antigravity dosya zamanları; `psutil` ile süreç varlığı; kotalar için `hermes usage --provider …` (arka planda, en çok 10 dk'da bir). Bu alt süreç dışında ağ çağrısı yoktur.

### Bilinen sınırlar
- Antigravity ve Claude masaüstü içinden görev okunamaz: yalnızca "açık / son etkinlik" gösterilir (bilinmiyor/boşta).
- Claude Code'da onay penceresi günlüğe yazılmaz; sessiz kalan işler (2–10 dk) "bilinmiyor" olur. `AskUserQuestion`/`ExitPlanMode` ve Codex onay istekleri "seni bekliyor" olarak tanınır.
- Panel, birincil ekranın çalışma alanına göre konumlanır; ada sürüklenince bulunduğu monitöre kenetlenir.
- Tray simgesinin tam konumu alınmaz; panel görev çubuğu köşesinden açılır.

Lisans: MIT.

---

## English

A local, **read-only** Windows 10/11 notification-area (tray) app that shows every AI agent running on your PC (Hermes, Claude Code, Codex, Antigravity, Claude desktop) in one place. No server, no telemetry, no model calls.

### What it shows
- **Tasks, not processes**: an open app does not mean a running agent.
- States: **working · waiting for you · idle · done · error · unknown**. With insufficient data it says "unknown" instead of guessing; nothing is shown as working after 10 minutes without activity.
- **Active time** (sum of gaps ≤5 min between events) is separate from **session time** (how long the session stayed open); every row has a last-activity time.
- Panel order: Waiting for you → Active → Recently finished → Queues (plugin) → Quotas → Upcoming scheduled jobs → Idle apps (collapsed).
- Always-present tray icon whose colour is the overall status (green working, amber waiting, red error, grey calm) with a count badge. Left click toggles the panel; right-click menu: show/hide floating island, mute notifications, privacy mode (hides titles), run at startup, quit.
- Floating island: a small black pill above the taskbar, draggable; click morphs it into the panel. When hidden, notifications still appear the same way (pill appears, expands, retracts, disappears).
- Esc or clicking elsewhere closes the panel (unless pinned 📌). Clicking a row opens the related folder.

### Install
```bat
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m agent_radar            :: tray app
.venv\Scripts\python -m agent_radar --snapshot :: JSON output, no UI
.venv\Scripts\python -m agent_radar --demo     :: fake anonymised data (for screenshots)
.venv\Scripts\python -m pytest -q              :: tests
```
Run without a console: `run_hidden.vbs` or `.venv\Scripts\pythonw.exe run_radar.pyw`. The "Run at startup" menu item writes this launcher to `HKCU\…\Run`. Requires the WebView2 runtime.

### Config and log
`%APPDATA%\agent-radar\config.json`, log `%APPDATA%\agent-radar\agent-radar.log`. Personal queues live in plugins under `agent_radar/plugins/` and are off by default.

### Data sources (all read-only)
Hermes `state.db` (SQLite `mode=ro`) and `cron/jobs.json`; `~/.claude/projects`; `~/.codex/sessions`; Antigravity file mtimes; process presence via `psutil`; quotas via `hermes usage --provider …` in a background thread (at most every 10 min). No other network access.

### Known limitations
- Antigravity / Claude desktop task details are unreadable → only "open / last activity".
- Claude Code does not log permission prompts, so silent runs (2–10 min) are "unknown". `AskUserQuestion`/`ExitPlanMode` and Codex approval requests are detected as "waiting".
- Panel positioning uses the primary work area; the island snaps to the monitor it is dragged to.
- The exact tray-icon position is not queried; the panel grows from the taskbar corner.

License: MIT.
