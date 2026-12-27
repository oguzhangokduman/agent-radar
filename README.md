# Agent Radar

[Türkçe](#türkçe) · [English](#english)

---

## Türkçe

Agent Radar, Windows 10/11'de Hermes, Claude Code, Codex, Antigravity ve Claude masaüstü etkinliğini tek yerde gösterir. Yerel kayıtları salt okunur izler. Sunucu açmaz, telemetri göndermez, model çağırmaz.

### Ne gösterir?
- **Görev takibi** (süreç değil): açık bir uygulama = çalışan ajan değildir.
- Durumlar: **çalışıyor · seni bekliyor · boşta · bitti · hata · bilinmiyor**. Veri yetmiyorsa tahmin etmez, "bilinmiyor" der. 10 dakikadan uzun süre etkinlik yoksa "çalışıyor" gösterilmez (boşta).
- **Aktif süre** (gerçekten çalışılan, ardışık olaylar arası ≤5 dk boşluklar toplanır) ile **oturum süresi** (oturumun açık kaldığı süre) ayrıdır; son etkinlik zamanı her satırdadır.
- Başlangıçlar sayaçta görünür. Bitişler 15 saniyelik gruplarda bildirilir. Onay, hata ve ilerleme uyarıları önceliklidir. Bildirime tıkladığında ilgili satır açılır.
- Aynı çağrı veya hata dört kez yinelendiğinde, yeniden deneme sırasında veya bazı etkin oturumlar 5 dakika sessiz kaldığında kontrol önerilir. Bunlar olası takılma işaretleridir. Ayrıntılarda son sekiz çağrıya kadar işlem dağılımı ve kayıtta bağı bulunan alt ajanlar görünür.
- **Teslim kutusu** izlenen oturumlardaki son biten işleri gösterir. Mesajı okumak veya çıktıyı açmak teslimi okundu olarak işaretler. Durumu elle değiştirebilirsin. Radar son 500 okundu kaydının özet kimliklerini tutar, mesajları arşivlemez.
- Tray simgesi her zaman vardır; rengi genel durum (yeşil çalışıyor, sarı seni bekliyor, kırmızı hata, gri sakin), üstünde sayı rozeti. Sol tık paneli açar/kapar. Sağ tık menüsü: yüzen adayı göster/gizle, bildirimleri sustur, gizlilik modu (başlıkları gizler), başlangıçta çalıştır, çıkış.
- Yüzen ada: görev çubuğunun üstünde küçük siyah hap, sürüklenebilir; tıklayınca panele dönüşür. Gizliyken de bildirimler aynı biçimde belirir (ada kısa süre görünür, bildirime genişler, geri toplanıp kaybolur).
- Esc veya pencere dışına tıklama paneli kapatır (📌 ile sabitlenmediyse). Paneli fare tekerleği veya dokunmatik yüzeyle kaydırabilirsin.
- Radar beklenmedik biçimde kapanırsa ayrı bir izleyici 3 saniye sonra uygulamayı yeniden başlatır. Art arda hatalarda bekleme süresi en fazla 60 saniyeye çıkar. Kapalı tutmak için bildirim alanındaki simgeye sağ tıklayıp **Çıkış** seç. İzleyici de kapanır. Windows başlangıç tercihin değişmez. İzleyici günlüğü `%APPDATA%\agent-radar\watchdog.log` dosyasındadır.
- Açılışta ada kısa bir selamlama gösterir. Varsayılan ad Windows kullanıcı adıdır. `config.json` içinde `greeting_name` ile değiştirebilirsin. Gizlilik modunda ad gösterilmez. Kurtarma sonrasında “Yeniden buradayım!” görünür.
- Görev satırını genişletince kayıtlı uygulamaya göre **Hermes’te aç** veya **Codex’te aç** ilgili oturuma gider. Claude Code için **Devam komutu** oturuma özel komutu gösterir.
- **Son mesaj** tıklandığında yerel kayıttaki son okunabilir ajan mesajından en fazla 2.000 karakter gösterir. Gizlilik modunda mesaj ve devam komutu gizlenir. Pixel kuyruğunda proje ve görev kodu eşleşirse mevcut metin çıktısı **Çıktıyı aç** ile açılır.
- **Takvim entegrasyonu (Google, Outlook, iOS/iCloud)**: Panelde birleşik etkinlik zaman çizelgesi ve yüzen adada ayarlanabilir hatırlatma bildirimleri (varsayılan 15 dk ve 0 dk) gösterir; AI/kota sıfırlama etkinlikleri otomatik etiketlenip filtrelenebilir. Paneldeki **`+`** yönetim çekmecesinden salt okunur ICS/WebCal bağlantısı veya yerel `.ics` dosyası eklenir; arka planda periyodik taranır ve yerel önbelleğe alınır.

### İzin istekleri

Codex ve Claude Code için `python -m agent_radar --permissions install` mevcut kullanıcı ayarlarını yedekler ve iki uygulamaya birer `PermissionRequest` kancası ekler. Kaldırmak için `python -m agent_radar --permissions remove` çalıştır. İzin isteği yüzen adayı genişletir. Ayrıntıları görmek için soruya tıkla. Radar kapalıysa veya bildirimler sessizdeyse kararı kaynak uygulama alır. Codex'te Ayarlar → Hooks bölümünde yeni kancayı incelemek gerekebilir. Açık oturumlar için uygulamayı yeniden başlatmak gerekebilir.

Ada her seferinde bir araç isteği gösterir. İki adımda tek seferlik onay verilir. Ret o isteği reddeder. Kapatma, 85 saniye bekleme veya gizlilik modu kararı asıl uygulamaya bırakır. Onay kutusu araç girdisini içerdiği için hassas bilgi gösterebilir.

Claude Code ve Hermes için ayrıntılarda **Her zaman izin ver** de çıkar (iki adımlı). Claude Code'da uygulamanın kendi "bir daha sorma" önerisi kullanılır (kural ve kapsam butonun altında yazar; düzenlemelerde bu oturum için tüm düzenlemeler). Codex bu alanı henüz kabul etmediği için orada yalnız tek seferlik karar vardır. İstek Claude Code'un kendi penceresinden yanıtlanırsa ada, oturum dökümündeki onay/sonuç kaydını görünce hemen kapanır.

Hermes'te **İzin isteğini gör** yerel ağ geçidindeki canlı oturumu sorgular. Karar öncesi istek içeriği, kimliği ve yürütme nesli yeniden kontrol edilir. Kimlik doğrulanamazsa Hermes'te incele. Antigravity ve serbest metin sorularında yanıtı kaynak uygulama alır.

### Kurulum
```bat
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m agent_radar            :: tray uygulaması
.venv\Scripts\python -m agent_radar --snapshot                :: UI olmadan JSON çıktı
.venv\Scripts\python -m agent_radar --snapshot --with-calendar :: takvim verisiyle JSON çıktı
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

A local Windows 10/11 tray app for Hermes, Claude Code, Codex, Antigravity and Claude desktop. It reads local activity logs without modifying them. No server, telemetry or model calls.

### What it shows
- **Tasks, not processes**: an open app does not mean a running agent.
- States: **working · waiting for you · idle · done · error · unknown**. With insufficient data it says "unknown" instead of guessing; nothing is shown as working after 10 minutes without activity.
- **Active time** (sum of gaps ≤5 min between events) is separate from **session time** (how long the session stayed open); every row has a last-activity time.
- Panel order: Waiting for you → Active → Recently finished → Queues (plugin) → Quotas → Upcoming scheduled jobs → Idle apps (collapsed).
- Always-present tray icon whose colour is the overall status (green working, amber waiting, red error, grey calm) with a count badge. Left click toggles the panel; right-click menu: show/hide floating island, mute notifications, privacy mode (hides titles), run at startup, quit.
- Floating island: a small black pill above the taskbar, draggable; click morphs it into the panel. When hidden, notifications still appear the same way (pill appears, expands, retracts, disappears).
- Esc or clicking elsewhere closes the panel (unless pinned 📌). Expand a row for recent tools, linked agents, messages and available session or output actions. The inbox tracks read status within recent tasks.
- A local supervisor restarts Radar after an unexpected exit, initially after three seconds. Repeated failures increase the delay up to one minute. Use the tray menu's **Quit** to stop both. Startup greets you by your Windows username or `greeting_name` in config, with the name hidden in privacy mode.
- Use `python -m agent_radar --permissions install` or `--permissions remove` for Codex and Claude Code permission hooks. Review new hooks in the host app. Requests expand the island. If Radar is closed or muted, the host handles the request. Closing the prompt, privacy mode or an 85-second timeout leaves the decision to the host. Hermes reviews use the running local gateway and revalidate the exact pending request.
- **Calendar integration (Google, Outlook, iOS/iCloud)**: Shows a unified timeline in the panel and Dynamic Island reminders (configurable, default 15m and 0m) with automatic badges/filtering for AI/quota reset events. Connect read-only ICS/WebCal URLs or local `.ics` files from the panel's **`+`** manage drawer; sources are polled in the background with a local cache.
- **Calendar writing for agents (iCloud)**: `radar_calendar.py` lets a local agent add, change or cancel its own events in an iCloud calendar already added to the panel. Every command previews first and writes only with the code from that preview. `radar_calendar.py login` opens a private window for an Apple app-specific password, stored in Windows Credential Manager.

### Install
```bat
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m agent_radar            :: tray app
.venv\Scripts\python -m agent_radar --snapshot                :: JSON output, no UI
.venv\Scripts\python -m agent_radar --snapshot --with-calendar :: JSON output with calendar data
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
