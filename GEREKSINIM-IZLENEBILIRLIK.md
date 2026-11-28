# Gereksinim İzlenebilirlik Matrisi

Bu matris `PLAN.md` gereksinimlerini tasarım, otomatik test ve saha kabul kanıtına bağlar. “Geçti” yalnızca kapsamı otomatik olarak kanıtlanan maddeler için kullanılır. Donanım veya başka işletim sistemi isteyen kontroller ayrıca açık tutulur.

## Çekirdek çalışma ve ses

| Kimlik | Gereksinim | Uygulama kanıtı | Doğrulama | Durum |
|---|---|---|---|---|
| OZ-CORE-001 | Aynı anda iki oynatma/çift zil olmayacak | `audio.PlaybackManager` tek kilidi | `test_second_simultaneous_play_is_rejected`, `test_same_time_events_play_in_sequence_and_validate_device_each_time` | Geçti |
| OZ-CORE-002 | Tek uygulama örneği çalışacak | `instance.SingleInstanceLock` | `test_second_instance_is_rejected_until_release` | Geçti |
| OZ-AUD-001 | Her olaydan önce cihaz doğrulanacak | `PlaybackManager.play` ve platform arka ucu | cihaz çağrı sırası testi | Geçti |
| OZ-AUD-002 | Eksik/bozuk/başlatılamayan seste yedek bip | gömülü WAV üretimi ve hata yolu | eksik, bozuk ve oynatma başlangıç hatası testleri | Geçti |
| OZ-AUD-003 | Seçili USB cihazı yoksa varsayılan çıkış denenir | varsayılan çıkışa geri dönüş | `test_missing_selected_device_beeps_on_available_default_output` | Geçti |
| OZ-AUD-004 | Hiç çıkış yoksa kritik görsel alarm ve günlük | başarısız `PlaybackResult`, zamanlayıcı bildirimi ve kalıcı alarm | `test_missing_device_is_critical_and_cannot_beep`; arayüz gizli kontrolü | Otomatik katman geçti; gerçek USB testi bekliyor |
| OZ-AUD-005 | Zil/anons ayrı çıkış seçimine hazır olacak | `announcement_device`, `device_for`, Ayarlar alanı, Windows WinMM aygıt kimliği | yapılandırma ve zamanlayıcı cihaz yönlendirme testleri | Otomatik yönlendirme geçti; iki gerçek cihazla saha testi bekliyor |

## Takvim ve zamanlama

| Kimlik | Gereksinim | Uygulama kanıtı | Doğrulama | Durum |
|---|---|---|---|---|
| OZ-CAL-001 | Haftalık şema ve manuel düzenleme | `generate_day`, haftalık program arayüzü | varsayılan şema ve ilk kurulum testleri | Geçti |
| OZ-CAL-002 | Tatil ilk/son günleri dâhil programı kapatır | `DateRule.matches`, `CalendarEngine` | yıl ve takvim testleri | Geçti |
| OZ-CAL-003 | Tören, sınav, kısaltılmış gün, telafi ve ikili oturum | tarih kuralı türleri, olay oturumu | öncelik ve tam yıl bağımsız beklenen liste testi | Geçti |
| OZ-CAL-004 | Çakışmalar kesin öncelikle çözülür ve gerekçe gösterilir | `CalendarEngine`: temel kural zinciri + tören katmanı, uygulanan/bastırılan kurallar | `test_priority` (zincir, her temel kural üzerine tören), `test_calendar_engine` (iki tören, tatil/sınav/kısaltılmış/telafi + tören), ön kontrol karar metni | Geçti (temel sıra geçici §4.5; tören katmanı 04.09.2026) |
| OZ-SCH-001 | Olay kimliği kalıcı olarak tekilleştirilir | `BellEvent.create` (kaynak kuraldan bağımsız kimlik), `RunState.completed` (zaman damgalı, kimlik sürümlü) | tekrar çalmama, yeniden başlatma, gün içi kural değişikliği, erteleme kalıcılığı, eski/bozuk/yeni durum dosyası eşitleme testleri | Geçti |
| OZ-SCH-002 | Uyku sonrası eski ziller topluca çalınmaz | tolerans ve kaçırma politikası; duraklatma sessize almayla aynı sözleşmede | uyku, gecikme, sessize alma ve duraklatma testleri | Geçti |
| OZ-SCH-005 | Uzun yayın sırasında vadesi gelen zil kaçırılmaz | `BellScheduler` meşgul penceresi (gecikme yayın bitişinden ölçülür) | `test_bell_due_during_long_scheduled_playback_plays_afterwards`, `..._manual_playback_plays_after_release` | Geçti |
| OZ-SCH-006 | Durum dosyası yazılamasa da ziller çalar, bozuk dosya veri kaybı üretmez | `RunState._save` hata yutma + tek kritik uyarı, karantina, 7 gün saklama | `test_state_save_failure_keeps_ticking_and_reports_once`, `..._quarantined_and_resynced`, `..._expire_by_age` | Geçti |
| OZ-SCH-003 | Saat sıçraması uyku süresinden ayrılır | duvar saati/tekdüze saat farkı | ileri saat sıçraması ve uyku ayrımı testleri | Geçti |
| OZ-SCH-004 | Türe göre kaçırma toleransı | `grace_seconds_by_type` | tür bazlı tolerans testi | Geçti |
| OZ-CAL-005 | İkili eğitimde sabah ve öğleden sonra oturumları çakışmadan üretilir | `defaults.build_dual_sessions`, `repair_session_overlap`, ders zilleri sayfasındaki oturum taslağı | `DualSessionSuggestionTests`, `SessionOverlapRepairTests` | Geçti |
| OZ-CAL-006 | Sınav haftasında sınav saatlerinde ders zili yerine hazırlık, başlangıç ve bitiş anonsları çalar; diğer ders zilleri isteğe bağlı sürer | `domain.ExamPlan`, `exams.exam_events`, `CalendarEngine` sınav katmanı, `dialogs.ExamDialog`, paketteki üç anons (`sinav-*.wav`) | `ExamEventTests`, `ExamOverlayTests`, `ExamSoundTests`, `--sinav-kontrol` öz-testi | Geçti; anonsların okul hoparlöründe dinlenmesi saha testinde |
| OZ-SIM-001 | Tam yılın her günündeki her olay alanı doğrulanır | `SimulationResult.compare` | bağımsız yıl kâhini; zaman, tür, oturum, ses, sıra ve kaynak karşılaştırması | Geçti |

## Yapılandırma, güvenlik ve arayüz

| Kimlik | Gereksinim | Uygulama kanıtı | Doğrulama | Durum |
|---|---|---|---|---|
| OZ-CFG-001 | Sürümlü, doğrulanan ve atomik yapılandırma | `ConfigRepository` | atomik tur, `.bak`, yol sınırı testleri | Geçti |
| OZ-CFG-002 | Yalnız güncel şema; eski/bozuk dosyada karantina + varsayılanla açılış | `config.ensure_current_schema`, `ConfigRepository.load` | eski sürüm/bozuk dosya kurtarma testleri | Geçti (göç zinciri 0.7'de bilinçli kaldırıldı; saha kurulumu yok) |
| OZ-CFG-003 | Paylaşılabilir güvenli yedek/geri yükleme | karmalı `.okulzili`; PIN ve günlük hariç | tur, değiştirilmiş paket ve üst dizin saldırısı testleri | Geçti |
| OZ-SEC-001 | Üç rol, karmalı PIN ve en az yetki | PBKDF2-HMAC-SHA256 ve rol izinleri; bozuk profil dosyası karantinası | PIN/bozuk özet/tepsi eylemi izin testleri, `test_unreadable_profile_file_is_quarantined_not_overwritten` | Geçti |
| OZ-SEC-002 | Yetki denetimi düğme durumuna bırakılmaz; yetkili oturum kilitlenebilir | `_require_permission` (ses durdurma, yönetim merkezi, profil yöneticisi dâhil), **Kilitle** düğmesi | `test_permissions` (kaynak ağacı denetimi) | Geçti |
| OZ-UI-001 | Türkçe ana pencere, tepsi ve hızlı eylemler | Tk arayüzü ve `TrayController` | kaynak/paket arayüz ve tepsi açılış kontrolleri | Otomatik geçti; manuel görsel tarama bekliyor |
| OZ-UI-002 | İlk kurulum sihirbazı ve ses testi | `InitialSetupDialog` (yalnız okul adı ve ses çıkışı), `SoundTestDialog` | ilk kurulum/arayüz kontrol kipleri, `test_initial_setup_only_asks_for_school_identity` | Geçti |
| OZ-UI-003 | Zil saatleri ve periyotları tümüyle sıfırlanıp yeniden oluşturulabilir | `ScheduleResetDialog`, `defaults.reset_weekly_schedule` | `WeeklyScheduleResetTests` | Geçti |
| OZ-UI-004 | Girişten sonra ana pencere açık kalır; çarpı sistem tepsisine indirir | `app._reveal_main_window`, `_hide_to_taskbar`, `_show_window` | `MainWindowRevealTests`, tepsi açılış kontrolü | Otomatik katman geçti; Windows'ta görsel doğrulama bekliyor |
| OZ-UI-005 | PIN oluşturma penceresi uygulamanın tasarım diliyle uyumlu | `PinDialog` | `test_pin_windows_no_longer_use_the_legacy_input_boxes`, kipli pencere yaşam döngüsü testi | Geçti |
| OZ-UI-006 | Kaçırılan/bekletilen/sessize alınan zil kullanıcıya görünür | `alerts.AlertLedger`, panel "Uyarı var", tepsi bildirimi, günlük sayfasında mesaj | `test_alerts` | Geçti |
| OZ-UI-007 | Cihaz kaybı çalışma sırasında fark edilir | beş dakikada bir arka plan ön kontrolü, salt seçim cihaz kutuları | kod incelemesi; gerçek USB çekme testi bekliyor | Otomatik katman hazır; saha testi bekliyor |
| OZ-UI-008 | Yeni sürüm kullanıcıya bildirilir; denetim kimlik göndermez, hiçbir şey kendiliğinden kurmaz ve kapatılabilir | `update_check.py` (yalnız `okulapp.org`, HTTPS, yönlendirme denetimi, 64 KB sınırı, haftalık), Hakkında "Güncellemeler" kartı, kenar çubuğu düğmesi, `update_check_enabled` | `test_update_check.py`, `test_packaging.py` ağ istisnası listesi | Otomatik katman hazır; okulapp.org `/okul-zili/surum.json` yayımlanınca canlı denetim bekliyor |
| OZ-PRE-001 | Saat, cihaz, dosya, yarınki tören, program, sonraki zil, yapılandırma, depolama, akademik takvim kapsamı ve otomatik başlatma ön kontrolü | `PreflightService`, `OkulZiliApp._autostart_checks` | eksik dosya/tören/cihaz/saat dilimi/yazılabilirlik testleri | Geçti |
| OZ-LOG-001 | Yerel dönen günlük ve dışa aktarma | `RotatingFileHandler`, Olay günlüğü arayüzü | yapılandırılmış kayıt, döndürme ve veri dizini değiştirme testleri | Geçti |

## Hizmet katmanı ve yerel panel (Faz 10)

| Kimlik | Gereksinim | Uygulama | Doğrulama | Durum |
|---|---|---|---|---|
| OZ-SVC-001 | Günlük eylemler Tk'siz tek hizmet katmanından geçer; yetki pencereden değil çağıranın rolünden okunur | `services.BellService`, `Actor`, `ServiceResult`; `app.py` eylem yöntemleri yerel aktörle devreder | `test_services.py` (yetki matrisi, meşgul, durum), `test_permissions.ServiceLayerGuardTests` (AST) | Geçti |
| OZ-SVC-002 | Tören, tatbikat ve ikaz sesleri yalnız yerelde ve açık onayla çalınır; bilinmeyen ses hiç çalınmaz (U3) | `services.SOUND_POLICY` (SAFE/CONFIRM/DRILL), `ring`/`ring_sequence` | `SoundPolicyTableTests`, `SoundPolicyTests` | Geçti |
| OZ-SVC-003 | Tören/ikaz yayını onaysız durdurulamaz; uzaktan duraklatma yoktur; susturma/erteleme hedef durumlu ve sınırlıdır (U10, U13) | `BellService.stop_audio`, `set_paused`, `set_muted_today`, `defer_next` | `StopAudioTests`, `StateActionTests` | Geçti |
| OZ-SVC-004 | Her eylem (ret dâhil) kim/hangi kaynak/hangi ses/sonuç ile günlüğe yazılır; serbest metin yazılmaz | `eylem` denetim kaydı | `AuditTests` | Geçti |
| OZ-NET-PNL-001 | Panel varsayılan kapalıdır; kapalıyken dinleyen kapı yoktur ve sunucu modülleri sürece yüklenmez | `panel_control.PanelController` (tembel `remote_panel` içe aktarımı), `remote_access` varsayılanları | `test_packaging.PanelPackagingTests` (alt süreç + AST), `test_app_panel.StartupTests`, `test_remote_access` modül yalıtımı | Geçti |
| OZ-NET-PNL-002 | Bu sürümde panel yalnız 127.0.0.1'i dinler ve yalnız geri döngü istemcisini kabul eder | `remote_panel.PanelServer` (AF_INET 127.0.0.1, karşı adres denetimi), `remote_access.ALLOWED_BIND_HOSTS` | `test_remote_panel.LifecycleTests`/`AccessControlTests`, `test_remote_access` (yerel olmayan `bind_host` kapalı yüklenir) | Geçti (yerel ağa açma Faz 11) |
| OZ-NET-PNL-003 | Tarayıcı kaynaklı saldırılar engellenir: `Host` izin listesi, `Origin`/`Referer` denetimi, oturuma bağlı belirteç, `HttpOnly; SameSite=Strict` çerez | `remote_panel` istek hattı | `test_remote_panel.AccessControlTests` (9 `Host`, 11 `Origin`/`Referer`, CSRF biçimleri) | Geçti |
| OZ-NET-PNL-004 | Panelin ayrı parolası vardır; yerel PIN ağdan kabul edilmez; parola kolay tahmin edilir olamaz (yaygın sözcük ve rakam/simgeli yazımı, klavye yürüyüşü, okul adı, dizi, yineleme); kaba kuvvet istemci anahtarı başına (geri döngü adresleri tek anahtar), kısa pencereli genel sınırla ve adresten bağımsız 24 saatlik sınırla durdurulur; art arda süren ve 24 saatte biriken deneme kritik uyarı üretir; yerel yönetici giriş kilidini sıfırlayabilir (U1, U2, U4) | `remote_access.validate_password` / `is_guessable_password`, `RemoteAccessRepository`, `throttle_key`, `PanelThrottle` (`take_client_alarm`, `take_sustained_alarm`, `reset`); `app._is_local_pin`, `PanelController.take_alarm_kind` / `reset_login_throttle` | `test_remote_access` (parola kuralı, tahmin edilebilirlik, sınırlayıcı, tek adres uyarısı, adres döndürme + yavaş tempo, 24 saatlik sınır, eşzamanlı deneme), `test_remote_panel.LoginTests` (127.0.0.1'den gerçek HTTP girişleriyle uyarı), `test_app_panel.SettingsTests` | Geçti |
| OZ-NET-PNL-005 | Oturumlar kısa ömürlüdür ve yalnız bellektedir; parola değişince/panel kapanınca düşer | `remote_access.SessionStore` (15 dk boşta, 8 saat, 5 oturum), oturum kuşağı (`generation` / `create_if_current`): doğrulaması parola değişimine denk gelen giriş oturum alamaz; `PanelController.set_password`, `PanelServer.stop` | `test_remote_access` oturum testleri, `test_remote_panel.PasswordChangeRaceTests`, `test_app_panel` (parola değişince oturumlar kapanır) | Geçti |
| OZ-NET-PNL-006 | Sunucu kaynak tüketimine dayanıklıdır: süre, başlık, gövde ve bağlantı sınırları; yalnız GET/POST; durdurma süre sınırlı | `remote_panel` sınır sabitleri (istek okuma 3 sn [başlık + gövde] / toplam 10 sn, 16 bağlantı, aşımda 503), gövdeden önce ucuz denetimler (`_post_precheck`), durdurma bayrağıyla uyanan işleyiciler, `PanelServer.stop` | `test_remote_panel.ProtocolTests`, `LifecycleTests` (asılı ve yavaş istemci, okuma süresi, gövdesi gelmeyen 16 bağlantı, gövde beklenmeden ret, 503, durdurmada işleyicilerin sonlanması) | Geçti |
| OZ-NET-PNL-007 | Panel yalnız güvenli sesleri sunar; tören/tatbikat sesi ve korunan yayının durdurulması panelden reddedilir; duraklatma sunulmaz | `remote_panel` eylem adresleri + `services` çift engeli | `test_remote_panel.ActionTests`, `RealServiceTests` | Geçti |
| OZ-NET-PNL-008 | Çıktı güvenlidir: tüm değişken metin kaçışlanır, dış kaynak yoktur, güvenlik başlıkları her yanıtta bulunur | `remote_panel._e`, sabit durağan dosya tablosu, CSP | `test_remote_panel.PanelPageTests` (XSS), `ProtocolTests` (başlıklar), `SourceTests` | Geçti |
| OZ-NET-PNL-009 | Panel ayarı kapalı-varsayılandır: ayrı sürümlü dosya, okunamıyorsa panel kapalı + karantina + uyarı; `ayarlar.json` şeması değişmez | `remote_access.RemoteAccessRepository` (`uzak-erisim.json`), `PanelController.state` | `test_remote_access` kapalı-varsayılan testleri, `test_app_panel` (okunamayan ayar → kapalı + kritik) | Geçti |
| OZ-NET-PNL-010 | Panel ayarı ve parola özeti paylaşım yedeğine girmez, yedekten yüklenmez | `backup._is_panel_settings_path`, dışa/içe aktarım denetimleri | `test_backup.PanelSettingsExclusionTests` | Geçti |
| OZ-NET-PNL-011 | Paneli yalnız yerel yönetici açar/kapatır ve parolasını belirler; panel açıkken yerel pencerede kalıcı rozet ve sistem kontrolü satırı vardır; genel giriş kilidi, 24 saatlik deneme sınırı ve art arda süren hatalı giriş kritik uyarı üretir; panel eylemleri ve giriş/çıkışlar olay günlüğü sayfasında Türkçe ve ayrıntılı okunur | `app._open_panel_settings` (`yapilandir`), `PanelSettingsDialog`, `PanelPasswordDialog`, `_render_panel_badge`, `preflight.panel_check`, `_poll_panel_alarm`, `app.format_log_line` | `test_app_panel.AppWiringTests` (AST), `test_app_panel.LogLineTests`, `test_preflight.PanelCheckTests`; pencereler 28.11.2026'da gizli pencereyle elle denendi | Otomatik katman hazır; gerçek kullanımda elle kabul bekliyor |
| OZ-NET-PNL-012 | Panel arızası zil motorunu etkilemez: kapı çakışması/başlatma hatası yalnız uyarıdır, panel her çıkış yolunda durur | `PanelController` (istisna sızdırmaz), `app._start_panel`/`_stop_panel` | `test_app_panel.RealServerTests` (kapı kullanımdayken zamanlayıcı turu ve elle zil), `AppWiringTests` | Geçti |
| OZ-NET-PNL-013 | Paketli uygulamada panel sunucusu çalışır (penceresiz exe'de günlük yolu dâhil) | `--panel-kontrol` → `remote_panel.self_test()`; `build.ps1` öz-test zinciri | `test_packaging.PanelPackagingTests`; kaynak koddan 28.11.2026'da çıkış kodu 0 | Kaynak koddan geçti; paketli exe üzerinde ilk derlemede doğrulanacak |
| OZ-NET-DOC-001 | Ağ kullanımı tek kanonik bölümde, giden/gelen ayrımıyla beyan edilir; çevrimdışı ilke testi gelen istisnayı modül bazında sınırlar | MIMARI.md "Ağ kullanımı", CLAUDE.md "Çevrimdışı ilkesi", `test_packaging._SERVER_MODULE_ALLOWANCES` | `test_runtime_has_no_network_client_dependency`, `test_server_exception_is_per_module_and_keeps_clients_forbidden` | Geçti (README, SECURITY.md ve site metinleri Faz 11.8'de) |

## Paketleme ve kabul kapıları

| Kimlik | Gereksinim | Paket/kanıt | Durum |
|---|---|---|---|
| OZ-PKG-WIN-001 | PyInstaller onedir ve Türkçe Inno kurucusu | `dist/OkulZili-Windows-x64`, `dist/installer` | Windows 11 paket kontrolü geçti |
| OZ-PKG-WIN-002 | Oturum açılış görevi; AC kısıtı kapalı; görev kurulumu başlatan hesaba yazılır, yazılamazsa bildirilir ve uygulamadan onarılabilir | `autostart.install_windows_task` (tetikleyici `-AtLogOn -User`, `USERDOMAIN\USERNAME`), Inno `ExecAsOriginalUser` + çıkış kodu denetimi (`--otomatik-baslatmayi-kur`), Sistem kontrolü "Otomatik başlatma" satırı ve **Otomatik başlatmayı onar**, `PrepareToInstall`, `verify-windows-install.ps1` (zaman aşımı = başarısız) | `test_autostart.py`, `test_packaging.py`; 22.10.2026'da yetkisiz kabukta denendi: 0.8.0'ın kullanıcısız tetikleyicisi "Erişim engellendi", kullanıcıya bağlı tetikleyici başarılı (0.8.0 kurulumunda görev hiç oluşmamıştı) | Otomatik katman hazır; 0.9.0 kurucusuyla standart kullanıcı + ayrı yönetici hesabında gerçek kurulum ve yeniden başlatma testi bekliyor |
| OZ-PKG-LNX-001 | `.deb`, systemd kullanıcı birimi, menü ve autostart | `dist/okul-zili_0.9.1_all.deb`; gömülü kütüphaneler `/usr/lib/okul-zili/vendor`, `md5sums` + `Installed-Size` | Paket içerik testi geçti; `python3-packaging` çakışması kaldırıldı; temiz Pardus/Ubuntu kurulumu bekliyor |
| OZ-PKG-OFF-001 | Çevrimdışı çalışma/kurulum | Windows kurucusu çalışma zamanını ve `tzdata`yı içerir; Linux için `prepare-linux-offline-bundle.sh` | Windows paket hazır; dağıtıma özgü Linux belleğinin temiz hedef sürümünde üretilmesi ve ağsız kabulü bekliyor |
| OZ-PKG-REL-001 | Karma, lisans, platform ve sürüm manifesti | `SHA256SUMS.txt`, `BAGIMLILIKLAR.md`, `SURUM-NOTLARI.md`, `THIRD_PARTY_LICENSES` (cffi, tzdata, Roboto dâhil), EXE/kurucu sürüm bilgisi | Geçti |
| OZ-PKG-BLD-001 | Derleme tekrarlanabilir: Python 3.12 zorunlu, bağımlılık ön denetimi, CI 3.10/3.11/3.12 | `build.ps1`, `testler.yml`, `customtkinter==5.2.2` sabitlemesi + vendor eşitlik testi | `test_packaging` | Geçti |
| OZ-DOC-001 | Türkçe belge seti | README, KURULUM, DONANIM, KULLANIM, SORUN-GIDERME, MIMARI | Metinler mevcut; gerçek ekran görüntüleri bekliyor |
| OZ-ACC-001 | Beş öğretim günü pilot | olay kimlikli günlük, uygulama içi pilot denetleyicisi ve `SAHA-KABUL.md` | Araç hazır; gerçek beş günlük günlük bekliyor |
| OZ-ACC-002 | Windows 10/11, Pardus 23, Ubuntu 22.04+, PipeWire ve PulseAudio matrisi | Saha test kayıtları | Windows 11 kurulum/görev/paket kontrolleri geçti; yeni kaldırma süreci tekrar testi, diğer platformlar ve ses altyapıları bekliyor |

## Açık karar

Kaynak şartnamedeki §4.5 metni sağlanmadığı için `PLAN.md` içindeki geçici öncelik sırası uygulanmıştır. Bu karar değişirse yalnızca kural önceliği ve ilgili test verileri güncellenmelidir; veri şeması değişikliği gerektirmez.
