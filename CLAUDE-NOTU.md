# Claude İçin Devir Notu — `arayuz-iyilestirme` Dalı

Bu dal (`arayuz-iyilestirme`), `main` (`6d3ff7d`) üzerinden açılmıştır. Kullanıcının isteği doğrultusunda masaüstü arayüzü ve web paneli modernleştirilmiş; özellikle **"Zilleri duraklat"** veya **"Bugün zil çalma"** açık bırakıldığında unutulmasını önleyen kalıcı durum göstergeleri eklenmiştir.

## Değiştirilen Dosyalar

1. **`src/okul_zili/ui_theme.py`**
   - Yeni anlamsal renkler: `ROW_ALT`, `CRITICAL_BG`, `CRITICAL_TEXT`.
   - Platforma duyarlı merkezi yazı tipi yardımcıları: `UI_FONT_FAMILY`, `DISPLAY_FONT_FAMILY`, `MONO_FONT_FAMILY`, `ui_font()`, `display_font()`, `mono_font()` (Windows'ta `Segoe UI Variable` / `Cascadia Mono`, Linux/Pardus'ta `Noto Sans` / `DejaVu Sans Mono`).
   - Saf (Tk'siz) yardımcı işlevler ve veri sınıfı:
     - `OperationalBanner` ve `operational_banner(paused, muted, playing_label, playing_elapsed_seconds, recess_music_active)` — öncelik sırası: `paused+muted` > `paused` > `muted` > `playing` > `recess_music`.
     - `format_countdown(seconds)` ve `format_elapsed(seconds)` — kısa Türkçe geri sayım ve geçen süre biçimlendirme.
     - `filter_log_records(records, category, query)` — Olay Günlüğü filtreleme mantığı.

2. **`src/okul_zili/app.py`**
   - **Kalıcı operasyonel durum şeridi ve başlık rozeti:**
     - Üst başlıkta `status_badge`, tüm sayfaların üstünde ise `status_strip` eklendi (`_render_operational_status`).
     - Ziller duraklatıldığında (kırmızı kritik ton), "Bugün zil çalma" açıkken (amber uyarı tonu) veya uzun yayın/teneffüs müziği sürerken (bilgi tonu) kullanıcı hangi sekmede olursa olsun görünür kalır.
     - Şerit üzerinde tek tıkla **"Zilleri sürdür"**, **"Sesi geri aç"** ve **"Yayını durdur"** kısayolları bulunur; tümü `BellService` ve `_require_permission("gunluk_eylem")` üzerinden çalışır (`_apply_permissions` içinde `operator_state` ile senkronize).
   - **Ana ekran (Dashboard) iyileştirmeleri:**
     - Sıradaki zil kartına canlı geri sayım (`format_countdown`) eklendi.
     - Ziller duraklatıldığında veya bugün sessizdeyken hero kartı doğrudan `ZİLLER DURAKLATILDI` / `BUGÜN SESSİZDE` uyarısı gösterir.
     - `run_button` (duraklatılmışken kırmızı) ve `mute_button` (sessizdeyken amber) etkin durumdayken vurgulanır; `_set_scheduler_paused` sonrası `_refresh_dashboard()` anında güncellenir.
   - **Görsel modernizasyon:**
     - Yan menü düğmelerine sade Unicode simgeler eklendi.
     - `ttk.Treeview` tablolarına (`schedule_tree`, `rules_tree`, `sound_tree`, `preflight_tree`) zebra satır renklendirmesi (`oddrow`/`evenrow`) ve merkezi yazı tipi uygulandı.
   - **Olay Günlüğü arama ve kategori filtresi:**
     - `log_search_var` arama kutusu ve `Tümü` / `Uyarılar` / `Kritik` / `Panel` sekmeli filtresi eklendi (`_log_records`, `_apply_log_filter`).

3. **`src/okul_zili/assets/panel/panel.css`**
   - Açık ve koyu tema renk değişkenleri masaüstü `ui_theme.py` petrol/slate paletiyle hizalandı (`#0f766e`, `#14b8b2`, `#f3f7f9`, koyu `#061721`/`#0a202c`).
   - Kart gölgeleri, düğme hover geçişleri ve `max-width: 560px` mobil ekranlarda tam genişlikli düğmeler eklendi (sıfır dış kaynak kuralı korundu).

4. **`tests/test_ui_theme.py`**
   - `UI_FONT_FAMILY`/`DISPLAY_FONT_FAMILY`/`MONO_FONT_FAMILY`, `format_elapsed`, `format_countdown`, `operational_banner` (tüm durumlar ve öncelik sırası) ve `filter_log_records` için standart `unittest` testleri eklendi.

## Bilinçli Olarak Dokunulmayan Yerler

- İş mantığı ve güvenlik katmanları (`services.py`, `scheduler.py`, `audio.py`, `remote_panel.py`, `permissions.py`, `config.py`) değiştirilmedi.
- `src/pystray/` ve `vendor/` klasörlerine dokunulmadı.
- Sürüm numarası (`0.9.1`) artırılmadı.
- `MIMARI.md` ve `KULLANIM.md` değiştirilmedi (birleştirme sırasında dil ve üslup bütünlüğünü senin koruman için bırakıldı).

## Doğrulama Sonuçları

- **Birim testleri:** `1024` test çalıştırıldı — **tümü geçti** (`783` çevrimdışı + `241` yerel soket testi; Windows'ta 1 POSIX izin testi atlandı).
- **Öz-testler (tümü çıkış kodu 0):**
  - `--paket-kontrol`
  - `--ilk-kurulum-kontrol`
  - `--istisna-kontrol`
  - `--sinav-kontrol`
  - `--arayuz-kontrol`
  - `--panel-kontrol`
  - `--gozetimsiz-kontrol`

## `main` Dalına Birleştirirken Öneriler

1. `git diff main..arayuz-iyilestirme` ile değişiklikleri gözden geçir.
2. Uygun görürsen `MIMARI.md` içindeki pencere yaşam döngüsü bölümüne kalıcı durum şeridi (`status_strip` / `operational_banner`) ve Olay Günlüğü filtresi için kısa bir not ekle.
3. Bir sonraki sürüm paketlenmeden önce `tools/site_ekranlari.py` ile ekran görüntülerini tazele.
4. Birleştirme tamamlandığında bu `CLAUDE-NOTU.md` dosyasını silebilirsin.
