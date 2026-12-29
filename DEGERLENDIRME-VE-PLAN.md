# Okul Zili — Mimari Değerlendirme ve Geliştirme Planı

Sürüm 0.6.2 (commit `c209f22`) üzerinde, beş boyutta (çekirdek/backend,
ses güvenilirliği, arayüz, güvenlik, sürdürülebilirlik) yapılan çok ajanlı
inceleme ve kritik bulguların karşıt doğrulaması sonucudur. Bu belge kalıcı
değerlendirme kaydıdır; koda dahil değildir, istenirse silinebilir.

---

## 1. Genel değerlendirme

Bu, profesyonel yazılımcı olmayan bir geliştiricinin yapay zekâ araçlarıyla
ürettiği bir proje için **beklenenin çok üzerinde disiplinli** bir kod tabanı.
Bir yazılım mimarı gözüyle en güçlü yanı, "zilin doğru saatte çalması"
sorununun ciddiye alınmış olması: enjekte edilebilir saat (`Clock` protokolü),
deterministik olay kimliği (SHA-256) + kalıcı tekilleştirme, tolerans
politikası, atomik yazma + `.bak` kurtarma ve ayrı iş parçacığında üstel geri
çekilmeli hata toparlanması. Bunlar çoğu ticari üründe bulunmayan desenler.

Kritik önemli nokta şudur: **bulguların hiçbiri zilin yanlış _saatte_
çalmasına yol açmıyor.** Riskler üç yerde toplanıyor:

1. **Linux/Pardus hattı fiilen doğrulanmamış.** Paket büyük olasılıkla temiz
   makinede hiç açılmıyor (kritik) ve uzun sesler 120 sn'de kesiliyor (yüksek).
   Windows hattı ise sağlam.
2. **7/24 gözetimsiz senaryonun köşe durumları.** Kritik bildirimde modal
   pencere ve bozuk günlükte donan bildirim döngüsü, "başında kimse yokken"
   sessiz arıza üretebiliyor.
3. **Veri/belge tutarlılığı.** Genel ayar kaydında elle eklenen zillerin
   silinmesi, telif belgelerinin kendi içinde çelişmesi, testlerin CI'da hiç
   koşmaması.

**Sonuç:** Windows'ta bugün üretime alınabilir olgunlukta. Linux dağıtımı
öncesi 3–4 zorunlu düzeltme var. Uzun vadeli bakımı sürdürülebilir kılmak için
`app.py` monoliti ve CI eksikliği ele alınmalı.

---

## 2. Boyut boyut artılar

### Çekirdek / Backend
- Katmanlar gerçekten ayrık: `domain.py` hiçbir iç modülü import etmiyor;
  `calendar_engine` → domain+holidays, `scheduler` → domain+calendar+audio.
  `MIMARI.md` kodla birebir örtüşüyor.
- Deterministik olay kimliği + kalıcı `RunState`: yeniden başlatmada çift çalma
  ve saat geri alınması yapısal olarak engellenmiş.
- `FakeClock` ile duvar saati ve tekdüze saat ayrı ilerletilebiliyor; tüm
  öğretim yılı gerçek zaman beklenmeden simüle edilip doğrulanıyor.
- Yapılandırma: `fsync`'li atomik yazma + her kayıtta `.bak` + bozuk dosyada
  yedekten kurtarma; kademeli v1→v6 şema göçü kullanıcı yollarını ezmiyor.

### Ses güvenilirliği
- Olay günlüğü `RotatingFileHandler` ile sınırlı (~12 MB tavan) — disk doldurma
  riski yok.
- Yedek bip **bellekte sentezleniyor**; dosya bozulması bip mekanizmasını
  etkilemiyor.
- Tek oynatma kilidi çift zili, tolerans penceresi kaçırılan zil yığılmasını
  engelliyor. Bildirim kuyruğu 500 ile sınırlı — bellek şişmesi yok.
- `preflight` gerçek riskleri önden yakalıyor: cihaz, saat dilimi, disk alanı,
  yarınki tören dosyaları.

### Arayüz
- `SafeModalToplevel`: CTk'nin Windows 11 grab/withdraw yarışını çözen özenli
  bir taban sınıf.
- Thread modeli doğru: zamanlayıcı ayrı thread, bildirimler `Queue` + `after`
  ile UI'a taşınıyor, tepsi callback'leri ana thread'e aktarılıyor.
- `report_callback_exception` override edilmiş: UI hatası zil motorunu
  düşürmüyor. `--arayuz-kontrol` gibi CLI öz-test bayrakları akıllıca.

### Güvenlik
- PIN saklama primitifleri doğru: PBKDF2-HMAC-SHA256, 310.000 tur, profil başına
  16 baytlık rastgele tuz, `hmac.compare_digest` ile sabit zamanlı karşılaştırma.
- Hiçbir `subprocess` çağrısında `shell=True` yok; tüm parametreler ayrı argüman
  (kabuk enjeksiyonu yok). `pickle/eval/exec/yaml.load` yok.
- Config'teki ses yolları mutlak yol / `..` / sürücü harfi için doğrulanıyor.
- Paylaşım yedeğine PIN karmaları ve günlükler girmiyor. MEB indirmesi https +
  `.meb.gov.tr` ile sınırlı, yönlendirme sonrası tekrar doğrulanıyor.

### Sürdürülebilirlik
- Çekirdek ciddi test edilmiş: 129 test ~30 sn'de, `FakeClock` senaryoları, tam
  öğretim yılı "oracle" karşılaştırması.
- Bağımlılık yüzeyi küçük (4 çalışma zamanı bağımlılığı, hepsinde üst sınır).
- `build.ps1` paket üretmeden önce test paketini koşuyor.

---

## 3. Bulgular (öncelik sıralı)

Önem etiketleri karşıt doğrulama sonrası düzeltilmiş hâlleridir. "Doğrulandı"
sütunu, ikinci bir ajanın kodu bağımsız okuyup kanıtladığı bulguları gösterir.

### 🔴 Kritik

| # | Bulgu | Dosya | Doğrulandı |
|---|-------|-------|:---:|
| K1 | **Linux .deb temiz Pardus/Ubuntu'da açılmıyor.** `customtkinter`/`darkdetect` ne `control` Depends'inde ne pakette; depoda da yok. Açılışta `ModuleNotFoundError`. `--paket-kontrol` dalı `miniaudio` import ediyor (deb'de yok). `verify-linux-install.sh` bunu yakalamıyor — Pardus hedefi sahada hiç doğrulanmamış. | `packaging/linux/control:6` | ✅ |

### 🟠 Yüksek

| # | Bulgu | Dosya | Doğrulandı |
|---|-------|-------|:---:|
| Y1 | **Genel ayar kaydı elle eklenen/düzenlenen zilleri siliyor.** Okul adı veya ses düzeyi gibi herhangi bir ayar kaydedilince `weekly_schedule` tümüyle `day_schedules`'tan yeniden üretiliyor; elle eklenen anonslar, düzenlenen ders saatleri ve `day_schedules` kaydı olmayan günlerin (Cmt/Paz) tüm programı kayboluyor. | `app.py:2510` | ✅ |
| Y2 | **Linux'ta 120 sn sabit zaman aşımı uzun sesleri ortadan kesiyor.** AFAD ikazları (~180 sn), 10 Kasım siren+İstiklâl (~182 sn), saygı+İstiklâl (~121 sn) 120. saniyede kesilip yerine bip çalıyor — tören/sivil savunma ortasında. Windows etkilenmiyor. | `audio.py:373` | ✅ |
| Y3 | **Bildirim döngüsü tek istisnayla kalıcı duruyor.** `_drain_notices` kendini yalnızca sonda `after(200)` ile planlıyor; içindeki `_refresh_logs` günlüğü katı UTF-8 okuyor. Elektrik kesintisiyle yarım kalan çok baytlı karakter `UnicodeDecodeError` fırlatır → döngü bir daha planlanmaz → kritik uyarılar gösterilmez, zil sonucu günlüğe yazılmaz, teneffüs müziği başlamaz. Ziller ayrı thread'de çaldığından arıza uzun süre fark edilmez. | `app.py:2911` | ✅ |
| Y4 | **Kritik bildirimde modal pencere döngüyü ve odağı kilitliyor.** Her kritik bildirimde `messagebox.showerror` + `focus_force`. Gözetimsiz makinede pencereler birikir, kuyruk 500'e dolunca bildirimler düşer; kullanıcı varken de odağı çalar. | `app.py:2901` | ✅ |
| Y5 | **İlk kurulum diyaloğu 1366×768 ekrana sığmıyor.** `InitialSetupDialog` sabit 720×810, kaydırılamaz; okullarda çok yaygın bu çözünürlükte "Programı oluştur" butonu görev çubuğu altında kalıyor. `AcademicCalendarDialog` (820×760) de benzer. | `app.py:449` | ✅ |
| Y6 | **Telif/dağıtım tutarsızlığı.** `SES-KAYNAKLARI.md` kendi içinde çelişiyor (AFAD "sentezlenir" vs "üç kayıt kullanılır"); `NOTICE` 0.6.0'da eklenen marş/AFAD kayıtlarını kapsamıyor; ham Cumhurbaşkanlığı `.wma`, MEB `.mp3` kayıtları **herkese açık** depoda. PolyForm Noncommercial lisansı üçüncü taraf kayıtları kapsayamaz. | `SES-KAYNAKLARI.md:59` | ✅ |

### 🟡 Orta (seçilmiş)

| # | Bulgu | Dosya |
|---|-------|-------|
| O1 | Çift veri modeli (`weekly_schedule`/`day_schedules`) senkron için **olay etiketi regex'ine** dayanıyor; iş kuralı Türkçe metne bağlı. `lunch_after` blok indeksinden hesaplanıyor, bloklu programda doğrulama hatası üretebilir. | `defaults.py:195` |
| O2 | Eski sürümden geçişte sezgisel çıkarım doğrulamaya bağlı; serbest düzenlenmiş v1/v2 config **güncelleme sonrası hiç açılmayabilir**. | `config.py:94` |
| O3 | `RunState` "tamamlananlar" listesi kronolojik değil **alfabetik** (SHA-256) kırpılıyor; birkaç ayda rastgele kayıtlar düşer, aynı gün yeniden başlatmada nadir çift çalma. | `scheduler.py:106` |
| O4 | Linux'ta uyku/uyanma `CLOCK_MONOTONIC` askıyı saymadığından **"saat sıçraması" (kritik)** sanılıyor; Pardus'ta her uyanma yanıltıcı kritik hata kutusu bırakır. | `scheduler.py:199` |
| O5 | Kayıt başarısız olursa bellekteki `self.config` geri alınmıyor; UI geçersiz durumu gösterirken motor eskisiyle çalışır. | `app.py:2483` |
| O6 | Çalma kilidi doluyken (manuel test tam zil saatine denk gelirse) vadesi gelen zil "tamamlandı" işaretlenip **hiç çalmıyor**; tolerans içinde yeniden denenmiyor. | `scheduler.py:263` |
| O7 | Çalma anında cihaz kaybolursa yedek bip yalnızca **kaybolan** cihazda deneniyor; varsayılan çıkışa düşülmüyor (yalnız çalma-öncesi dalda var). | `audio.py:514` |
| O8 | Elektrik kesintisi + otomatik açılış sonrası ziller **PIN girilene kadar** çalmıyor (`OkulZiliApp` yalnız `LoginDialog` sonrası kuruluyor). | `app.py:3263` |
| O9 | `bell_volume != 100` iken her çalmada tüm dosya Python döngüsüyle örnek örnek ölçekleniyor (önbelleksiz); eski makinede zili geciktirir. PCM16 olmayan WAV ses düzeyi değişince bip'e düşer. | `audio.py:446` |
| O10 | `app.py` **god object**: ~2050 satırlık tek sınıf, 3283 satırlık dosya. Son dört sürümün dördü de bu dosyanın hatalarını düzeltmiş. | `app.py:988` |
| O11 | `'yonetici'` sihirli dizesi **19 kez** tekrar; engellenen kullanıcı geri bildirim almıyor. `auth.py`'deki izin matrisi kullanılmıyor. | `app.py` |
| O12 | Ölü kod: bağlantısız `_edit_event/_delete_event/_assign_sound`; `_selected_event` yanlış indeksleme yaparsa ileride sessiz veri bozulması. | `app.py:2599` |
| O13 | **Testler hiçbir CI'da koşmuyor.** Tek workflow yalnız web sitesini yayımlıyor; PR'lar ajan dallarından otomatik test güvencesi olmadan geliyor. | `.github/workflows/` |
| O14 | Depoda ~75 MB ses; türetilmiş WAV'lar ham kaynaklarla **birlikte** git'te, LFS yok. Bir kayıt her yenilendiğinde depo kalıcı ~60 MB büyür. | `assets/sounds/` |
| O15 | "Ağ istemcisi yok" testi delik (`urllib.request` yakalanmıyor); `MIMARI.md` "ağ çağrısı yapmaz" derken `sound_catalog.py` MEB indiriyor. Belge-kod çelişkisi. | `tests/test_packaging.py:90` |
| O16 | EventEditor kullanıcıya **ham iç kimlikler** gösteriyor (`ders_baslangici`, serbest metin "ses kimliği"); yazılımcı olmayan personel için fiilen kullanılamaz. | `app.py:282` |

### 🟢 Düşük (özet)
Yüksek DPI'da Treeview satır kırpılması; Windows'a özgü font adları Linux'ta
yok (87 dağınık `CTkFont`); tarih biçimi tutarsızlığı (ISO vs gg.aa.yyyy);
`RuleEditor` diğer diyaloglardan farklı görsel dil; şema sürümü sabiti iki
yerde; giriş PIN deneme sınırı yok; `profiller.json` dosya izni sınırlanmamış;
Windows tek-örnek kilidi `Local\` ad alanında (hızlı kullanıcı değiştirmede iki
kopya); `KURULUM.md` eski 0.1.0 dosya adları; `MIMARI.md` modül listesi 22
modülün 10'undan fazlasını atlıyor.

### Saha bulgusu: "Saygı + marş" düğmesinde saygı duruşu sessiz (bu makinede doğrulandı)

Referans yanlış değil; dosyanın kendisi sessiz. Zincir şöyle:

- Ana sayfadaki "Saygı + marş" düğmesi `config.sounds["saygi_1dk_istiklal"]`
  üzerinden **veri dizinindeki** `sesler/saygi_1dk_istiklal.wav` dosyasını çalar.
- Bu makinedeki dosya 0.6.2 paketindeki kayıt değil: 96,8 sn, 44,1 kHz stereo,
  17 MB — ve **ilk ~30 saniyesi saf dijital sessizlik** (RMS ölçümüyle
  doğrulandı), marş ~30. saniyede başlıyor. "Saygı duruşu kısmında ses
  çalmıyor" algısının nedeni bu.
- Dosyanın kaynağı: 0.3.0 sürümünde bu ses için MEB'in resmî dosyasına
  (`erzin.meb.gov.tr/...1dakikaliksaygidurusuveistiklalmarsi.mp3`) indirme
  bağlantısı vardı ve indirme bu makinede yapılmış. MEB'in kendi dosyası saygı
  duruşu bölümünü sessizlik olarak içeriyor.
- 0.6.x yükseltmesi (`upgrade_bundled_sounds_v06`) yalnızca **bayt bayt
  bilinen eski varsayılanları** değiştirir; kullanıcının indirdiği bu dosyayı
  (doğru bir kararla) ezmedi. Paketteki yeni kayıt (`saygi-istiklal.wav`,
  121,5 sn, baştan sona dolu) sağlam ve Sesler sayfasından "paket sesini geri
  yükle" ile tek tıkla etkinleştirilebilir.
- Ürün düzeyinde kalıcı çözüm için plana madde eklendi (Faz 0'a bakın). Not:
  0.3–0.5 döneminde MEB indirmesi yapan **tüm saha kurulumları** aynı durumda.
- İkincil not: paketteki yeni kayıt 121,5 sn olduğundan Linux'taki 120 sn
  zaman aşımı (Y2) bu sesi de son saniyelerinde keser.

### Saha bulgusu: "İstisna ekle" penceresi neden farklı görünüyor

`Tatil ve törenler → İstisna ekle` düğmesi `RuleEditor` diyaloğunu açar
(`app.py:314-377`). Bu, uygulamadaki **tamamı klasik ttk widget'larıyla
kurulu tek diyalog**: kart/gölge yok, `_dialog_title` yok, gri sistem
butonları, tarih girişi `YYYY-AA-GG` (ISO), "Tür" kutusunda ham enum değerleri
(`tarihe_ozel_program`, `kisaltilmis_gun`...). Diğer tüm diyaloglar 0.3.0'daki
CustomTkinter yeniden tasarımından geçmiş; `RuleEditor` o geçişte unutulmuş.
İçinden açılan "Olay ekle" (EventEditor) da ham iç kimlikler istiyor (O16).
Yani kod hatası değil, tamamlanmamış görsel geçiş — Faz 2'ye somut madde
olarak eklendi.

### İki inceleme arasında çelişen tek nokta (kendim doğruladım)
**Yedek arşivinde ters bölü ile dizin kaçışı (`backup.py:95`).** Güvenlik ajanı
"korumalı", ses/güvenilirlik ajanı "Windows'ta kaçış mümkün" dedi. Kendi
testimin sonucu (12.08 güncellemesi): Python'un `zipfile`'ı ters bölüyü hem
**yazarken** hem — kritik olan bu — ham baytları elle yamalanmış bir arşivi
**okurken** `/` olarak normalize ediyor; ad `dosyalar/../../x.wav` biçimine
dönüşünce mevcut `..` denetimi yakalıyor. Yani açık sömürülemez durumda;
**güvenlik ajanı haklıydı** (ses ajanının "deneysel doğrulaması" zip
okuyucusunu atlayıp `joinpath`'i doğrudan test etme hatasıydı — ilk denememde
ben de aynı hataya düştüm, regresyon testi yazınca ortaya çıktı). Yine de
`backup.py`'ye iki satırlık savunma katmanı eklendi (ters bölü/`:` içeren
adların açık reddi) ve bayt yamalı gerçek arşivle regresyon testi eklendi.

---

## 4. Geliştirme planı

> **Durum (12.08.2026):** Karar — saha kurulumu olmadığı için geriye dönük
> uyumluluk katmanları tutulmayacak. Bu doğrultuda uygulananlar:
> - **Sadeleştirme:** v1→v6 şema göç zinciri, `infer_day_schedule` sezgiselleri,
>   `upgrade_bundled_sounds_v06/v061` ve `upgrade_bell_roles` kaldırıldı; şema
>   sürümü tek sabitte (`domain.CURRENT_SCHEMA_VERSION`). Okunamayan/eski ayar
>   dosyası artık silinmeden `ayarlar.json.bozuk-<tarih>` olarak kenara alınıp
>   varsayılanla açılıyor ve kritik panelde bildiriliyor.
> - **Faz 0 tamam:** Y1 (`apply_general_settings` saf fonksiyonu + regresyon
>   testleri; ayar kaydı artık elle eklenen olaylara dokunmuyor; "Programı
>   oluştur" da anons/tören olaylarını koruyor), Y3 (bildirim pompası ve pano
>   `try/finally`; günlük/pilot okumaları `errors="replace"`), Y4 (kritik
>   modal kaldırıldı → kalıcı uyarı paneli + tepsi bildirimi; odak çalınmıyor),
>   O5 (`_apply_config`: kayıt başarısızsa bellek/motor değişmiyor), O6
>   (`busy` sonucu: kilit doluyken zil tolerans içinde yeniden deneniyor).
> - **Yeni özellikler:** Ana sayfada büyük canlı saat + Türkçe tarih (hero
>   kartı iki sütun); isteğe bağlı, varsayılanı kapalı SNTP saat doğrulaması
>   (`time_check.py`, TÜBİTAK UME + havuz sunucuları, yalnız uyarır, saate
>   yazmaz) ve Temel ayarlar'da anahtarı.
> - **Ayrıca:** `SafeModalToplevel` pencereyi ekrana kırpıyor (Y5'in sistemik
>   yarısı), O15 ağ testi düzeltildi (istisna listesi: `sound_catalog`,
>   `time_check`), yedek içe aktarmada ters bölü reddi, bu makinedeki
>   `saygi_1dk_istiklal.wav` paket kaydına döndürüldü. 135 test + iki arayüz
>   öz-testi geçiyor.
> - **Kararla düşen maddeler:** ses dosyaları depodan/paketten çıkarılmayacak;
>   saygı duruşu için "yükseltme allowlist'i" gerekmiyor (saha kurulumu yok).
> - **Değişiklik sonrası karşıt inceleme (5 ajan):** iki doğrulanmış yeni hata
>   bulundu ve kapatıldı — (a) kurtarma akışının varsayılanlar dalı `save()`
>   üzerinden son `.bak` yedeğini bozuk dosyayla eziyordu (artık `.bak` da
>   karantinaya kopyalanıp `_write_current` kullanılıyor; regresyon testi
>   `.bak` içeriğinin korunduğunu doğruluyor), (b) "zil bekletildi" uyarısı
>   çalma sonucu taşıdığı için pilot güvenlik kapısını yanlış düşürüyordu
>   (bildirim artık kaçırılan/sessize alınan uyarılarla aynı sözleşmede,
>   result=None). Orta bulgular da kapatıldı: kritik uyarı paneline
>   "Uyarıları onayla" düğmesi, kritik girdide ön kontrol uyarılarının
>   panelde korunması, saat doğrulamasının yeniden etkinleştirmede uyandırma
>   olayıyla hemen ölçmesi ve eşik-geçiş tabanlı tek uyarı, SNTP yanıtında
>   mod/stratum denetimi, `_busy_notified` sınırı, karantina adının tek
>   üretimi, izlenebilirlik belgesi güncellemesi. Son durum: **138 test + iki
>   arayüz öz-testi geçiyor.** Bilinen küçük açıklar: çok dar pencerede hero
>   metin kırpılması (Faz 2 ile), `AcademicCalendarDialog` `minsize`'ının
>   ekran kırpmasını 8 px aşabilmesi (Faz 2 buton çubuğu işiyle).

Fazlar öncelik ve bağımlılığa göre sıralı. Her madde küçük, yerel ve mevcut
test altyapısıyla güvence altına alınabilir. Önerilen kural: her düzeltmeye
başarısızlığı önce gösteren bir regresyon testi eşlik etsin.

### Faz 0 — Veri kaybını ve sessiz arızayı durdur (acil, Windows dahil)
Bunlar bugünkü Windows kullanıcısını da etkiliyor; sürüm beklemeden yapılmalı.

> **Durum:** Faz 0 tamamlandı (yukarıdaki "Faz 0 tamam" kaydı); maddeler
> özgün hâlleriyle duruyor.

- [x] **Y1** — `_update_settings`'te `weekly_schedule`'ı sıfırdan üretmeyi bırak.
  Yalnız `preparation_enabled` değiştiyse mevcut olay listesini dönüştür;
  `day_schedules`'ta olmayan günlerin girdilerini koru. Regresyon testi: elle
  anons ekle → ses düzeyini kaydet → anonsun durduğunu doğrula.
- [x] **Y3** — `_drain_notices` ve `_refresh_dashboard` gövdelerini `try/finally`
  içine al, `after(200)` çağrısını `finally`'de yap. `_refresh_logs` ve
  `pilot_log.analyze_files`'ta `read_text(errors="replace")` + `UnicodeDecodeError`
  yakala.
- [x] **Y4** — Kritik bildirimi modal yerine kalıcı uyarı şeridi + `tray.notify`
  ile göster; modal gerekiyorsa tekilleştir ve günlük/müzik kararını pencereden
  **önce** tamamla. Aynı hata için tekrar pencere açma.
- [x] **O5** — `_save_config` başarısızsa kayıt öncesi `config` kopyasına geri
  dön ve `_refresh_all` ile ekranı eski duruma çiz.
- [x] **O6** — "Başka zil çalıyor" sonucunda olayı `mark` etme; tolerans dolana
  dek yeniden denensin (`PlaybackResult`'a `busy` alanı ekle).
- [x] **Saygı duruşu (saha bulgusu)** — (a) yapıldı, (b) saha kurulumu
  olmadığı için kararla düştü. Özgün metin, iki adım: (a) bu makinede Sesler
  sayfasından `saygi_1dk_istiklal` için paket sesini geri yükle; (b) kalıcı
  çözüm olarak 0.3–0.5'te MEB'den indirilen eski dosyayı yükseltme
  allowlist'ine ekle (bilinen SHA-256 karmasıyla) **veya** preflight'a "uzun
  süreli baştan sessizlik" denetimi ekleyip kullanıcıya paket sesine dönmeyi
  öner.

### Faz 1 — Linux/Pardus'u gerçekten çalışır kıl (dağıtım öncesi zorunlu)
Pardus hedefi bugün doğrulanmamış. **Temiz bir Pardus 23 sanal makinesinde
uçtan uca kurulum testi yapılmadan Linux paketi dağıtılmamalı.**

> **Durum (12.08.2026):** Dört madde de uygulandı; 143 test geçiyor. Temiz
> Pardus 23 sanal makinesinde uçtan uca kurulum doğrulaması hâlâ zorunlu
> kapı olarak bekliyor — bu, kod değil saha adımıdır.

- [x] **K1** — `customtkinter` 5.2.2, `darkdetect` 0.8.0 ve `packaging` 26.2
  `vendor/` altına alındı (bkz. `vendor/README.md`); her iki deb üretim yolu
  (`build-deb.sh` ve `tools/build_deb.py`) bunları paket içine gömüyor —
  kurulumda pip/ağ gerekmez. `--paket-kontrol` Linux'ta miniaudio yerine
  ffmpeg varlığını denetliyor; `verify-linux-install.sh` importlara
  `customtkinter, darkdetect, packaging` ekledi. `THIRD_PARTY_LICENSES`'a
  packaging lisansı, `BAGIMLILIKLAR.md`'ye gömme notu eklendi.
- [x] **Y2** — Linux çalma zaman aşımı dosya süresi + 15 sn payından
  türetiliyor (`audio.playback_timeout_seconds`); süre okunamazsa 600 sn üst
  sınır. Windows'un süre-türevli davranışıyla hizalandı. Regresyon: 180 sn'lik
  WAV'ın zaman aşımı süreyi aşıyor.
- [x] **O4** — İki katman: `SystemClock.monotonic` Linux'ta `CLOCK_BOOTTIME`
  kullanıyor (askıda geçen süre sayılır); ayrıca 30 sn'yi aşan pozitif kayma
  artık kritik "sıçrama" değil "uyku/bekleme veya saatin ileri alınması"
  uyarısı. Geriye alma ve küçük ileri sıçramalar kritik kalıyor.
- [x] **O13** — `.github/workflows/testler.yml`: her PR ve main push'unda
  test paketi `ubuntu-latest` + `windows-latest` üzerinde koşuyor.

### Faz 2 — Küçük ekran, kullanılabilirlik, gözetimsiz çalışma
- [ ] **Y5** — Tüm sabit boyutlu diyalogları `_dialog_card` üzerinden geçir veya
  `_activate_modal`'da genişlik/yüksekliği ekrana kırp; uzun formlarda buton
  çubuğunu pencereye sabitle. 1366×768'de test et.
- [x] **O8** *(12.08.2026)* — Uygulama girişten önce salt görüntüleme
  yetkisiyle kuruluyor; zamanlayıcı PIN beklemeden çalışıyor. Giriş penceresi
  yalnız yetki yükseltiyor; kapatılırsa ziller sürer, başlıktaki yeni "Giriş"
  düğmesi çalışırken PIN ile yükseltmeye izin verir. `_apply_permissions`
  çift yönlü oldu (`set_role`). `ensure_generated_sounds` hatası artık
  ölümcül değil; kritik panelde bildirilir, ziller yedek biple sürer.
  Kabul: yeni `--gozetimsiz-kontrol` öz-testi (iki doğrulama betiğine
  eklendi) bu makinede geçti.
- [x] **O7** *(12.08.2026)* — Çalma anındaki cihaz kaybında yedek bip
  başarısızsa `'varsayilan'` çıkışta bir kez daha deneniyor; iki dal aynı
  davranışta. Regresyon testi eklendi.
- [x] **O16** *(12.08.2026)* — EventEditor artık tür için `EVENT_LABELS`,
  ses için katalog etiketli readonly combobox (katalogda olmayan kimlik
  olduğu gibi listelenir), oturum için Türkçe etiketler kullanıyor; ham
  kimlik hiçbir alanda görünmüyor.
- [x] **RuleEditor CTk geçişi** *(12.08.2026)* — `_dialog_card` +
  `_dialog_title` + CTkEntry/CTkComboBox kalıbına alındı; "Tür" kutusu
  `RULE_LABELS` Türkçe etiketleriyle, tarih girişleri gg.aa.yyyy (eski ISO da
  kabul edilir, `_parse_turkish_date`). Olay tablosu stilli ttk.Treeview
  olarak kaldı ve ses sütunu katalog etiketi gösteriyor; kurallar sayfası
  tarihleri de gg.aa.yyyy oldu. Kabul: yeni `--istisna-kontrol` öz-testi
  (iki doğrulama betiğine eklendi) + ekran görüntüsüyle görsel doğrulama.

### Faz 3 — Belge ve depo hijyeni
> Karar (11.08.2026): **Zil sesleri paketten ve depodan çıkarılmayacak.**
> Aşağıdaki maddeler yalnızca belge tutarlılığı ve depo bakımıyla ilgilidir;
> hiçbir ses dosyası silinmez.

- [x] **Y6 (revize)** *(12.08.2026)* — `SES-KAYNAKLARI.md` tek tutarlı
  hikâyeye indirildi: "paketle sunulan kayıtlar" ve "uygulamanın ürettiği
  sesler" iki net grup; AFAD bölümü paket kayıtlarını esas alıp senteze
  yalnız yedek üretim olarak atıf yapıyor; "pakete kopyalanmaz" çelişkisi
  kaldırıldı. `NOTICE` 0.6.0'da eklenen tüm kayıtları (marşlar, saygı
  duruşu, 10 Kasım, AFAD) sayıyor ve lisans sınırını belirtiyor.
  `sound_assets.py`'deki eski AFAD yorumu düzeltildi.
- [x] **O14 (revize)** *(12.08.2026)* — `.gitattributes`'a `*.wav *.mp3
  *.wma *.m4a *.flac *.ogg *.otf *.ttf binary` işaretleri eklendi (vendor
  yazı tipleri dahil). Ses dosyaları depoda kalıyor; kayıt yenilemelerini
  gerektiğinde toplu yapmak yeterli.
- [x] **O15** — Test düzeltmesi Faz 0'da yapılmıştı; kalan `MIMARI.md`
  hizalaması tamam: modül listesi 25 modüle tamamlandı (çekirdek/ses/destek/
  arayüz gruplarıyla), zaman politikası O4 sonrası davranışı anlatıyor,
  "Şema v4" → v6, Linux paket paragrafına gömülü arayüz kütüphaneleri
  eklendi.
- [x] **Sürüm tek kaynaktan** *(12.08.2026)* — `tools/build_deb.py` ve
  `packaging/linux/build-deb.sh` sürümü `okul_zili.__version__`'dan okuyor;
  sürüm senkron testi artık iki deb üreticisini, `KURULUM.md`'yi ve
  `SURUM-NOTLARI.md` başlığını da denetliyor. `KURULUM.md`'deki eski 0.1.0
  adları güncellendi ve kaldırılan şema göçüne atıf, karantina davranışıyla
  değiştirildi.

### Faz 4 — Yapısal borç (kademeli, acil değil)
- [x] **O1/O2** *(12.08.2026, şema v7)* — Elle eklenen olaylar artık ayrı
  `extra_events` alanında; `weekly_schedule` yalnız ders akışı iskeletini
  içerebilir (doğrulama bunu zorlar) ve "Programı oluştur" iskeleti saf
  biçimde `day_schedules`'tan türetir — koruma filtresi/etiket bağımlılığı
  kalmadı (etiket metinleri yalnız görüntüleme amaçlı). Günlük plan
  `combined_weekly` ile birleştirilir; tören birleşimi ve telafi günleri ek
  olayları da taşır. Program sayfasındaki "Ek olaylar" penceresi elle
  eklenen olayları ilk kez listeler/düzenler/siler (eski "Gelişmiş zil
  ekle"nin silme yüzeyi yoktu). v6 dosyası açılışta tek adımlık
  ayrıştırmayla v7'ye çevrilir (veri kaybı yok; göç zinciri değil).
  Kişisel ders saati düzeltmeleri `DaySchedule` parametreleriyle temsil
  edilemediğinden haftalık iskelet kalıcı kalır; "tam türetim" bilinçli
  olarak kapsam dışı bırakıldı.
- [ ] **O10** — `app.py`'yi kademeli böl: ✅ (1) diyaloglar `dialogs.py`'de
  *(12.08.2026: 13 diyalog sınıfı + SafeModalToplevel + etiket sözlükleri
  taşındı; app.py 3400 → 2640 satır; beş öz-test + 147 test güvencesinde)*;
  ⬜ (2) her sayfa kendi sınıfı; ⬜ (3) zamanlayıcı+kuyruk+tepsi köprüsü
  `runtime.py`.
- [x] **O11/O12** *(12.08.2026)* — 14 sessiz `self.role != "yonetici"`
  kontrolü `_require_permission("yapilandir")` oldu: engellenen kullanıcı
  artık uyarı görüyor ve olay günlüğe yazılıyor (ölü `_edit_event` ailesi
  Faz 0 çalışmasında zaten kaldırılmıştı).

### Faz 5 — Güvenlik sertleştirme (düşük ama ucuz)
- [x] *(12.08.2026)* Giriş ekranında profil bazlı kalıcı hatalı deneme
  sayacı (`auth.LoginThrottle`, `giris-denemeleri.json`): dört serbest
  denemeden sonra üstel artan bekleme (2, 4, 8… sn; tavan 300 sn); başarılı
  giriş sayacı sıfırlar; dosya yazılamazsa giriş engellenmez. Yönetici PIN
  asgari uzunluğu 6 hane (diğer profiller 4); ilk kurulum ve profil
  yönetimi metinleri güncellendi.
- [x] *(12.08.2026)* `profiller.json` POSIX'te 0o600 ile yazılıyor
  (Windows'ta veri dizini kullanıcı ACL'siyle sınırlı — belgelendi).
  `MIMARI.md` PIN'in "güvenlik sınırı değil caydırıcılık" olduğunu
  açıkça söylüyor.
- [x] Ters bölü/`:` reddi Faz 0'da yapılmıştı; kalan
  `resolve().is_relative_to(staging)` savunma katmanı içe aktarmaya
  eklendi *(12.08.2026)*.
- [x] *(12.08.2026)* Geri yükleme mesajı "bozulmaya karşı denetlenerek geri
  yüklendi" biçimine getirildi ve yedeğin güvenilir kaynaktan alınması
  gerektiği eklendi.

### İkinci denetim (04.09.2026, sürüm 0.7.1) — bulgular

0.7.1 (`f52210a`) üzerinde üç alanlı (zamanlayıcı/alan mantığı, arayüz/yaşam
döngüsü, ses/paketleme) ikinci bir denetim yapıldı. Bulgular kod üzerinde,
bir kısmı gerçek motorla küçük betiklerle çalıştırılarak doğrulandı. Hiçbiri
"yanlış saatte zil" değil; hepsi sessiz arıza, çift/kayıp zil ya da örtük
ortam bağımlılığı sınıfından. Aşağıdaki Faz 6–8 bu bulguların planıdır.

| # | Bulgu | Dosya |
|---|-------|-------|
| D1 | **Olay kimliğine kaynak kural adı giriyor.** Tören günü korunan tüm haftalık olaylar kural adıyla üretildiğinden bugüne tören eklemek/adını düzeltmek günün tüm kimliklerini değiştirir → tolerans içindeki zil ikinci kez çalar, erteleme düşer (deneysel). | `domain.py:385`, `calendar_engine.py:46` |
| D2 | **Günde yalnız tek kural kazanıyor.** İkili eğitimde sabah+öğle iki tören kuralının ikincisi sessizce bastırılır; tören+kısaltılmış gün → tam gün zil; tören+elle tatil kuralı → tatilde tüm ziller; tören+telafi → telafi dersleri kaybolur (`day.weekday()`); tören↔sınav eşitliğinde kazananı ad belirler. | `calendar_engine.py:34,57` |
| D3 | **Durum dosyası yazımı korumasız.** Disk dolu / antivirüs kilidi → `tick` yarıda kesilir, ziller 60 sn geri çekilmeyle teker teker işlenir, çoğu tolerans dışı düşer; `completed` sözlük sırasıyla kırpılır (ikili eğitimde ~8 günde rastgele kayıt düşer); okunamayan dosya sessizce sıfırlanır; aynı kimlikli iki olay aynı turda iki kez çalar. | `scheduler.py:87,113,118` |
| D4 | **Çalma zamanlayıcıyı bloklıyor.** 3 dakikalık AFAD/10 Kasım kaydı ya da elle yayın sırasında vadesi gelen zil toleransı aşıp "kaçırıldı" olur. | `scheduler.py:288` |
| D5 | **Ses düzeyi ölçekleme her zilde, önbelleksiz** (eski O9 açık kalmış); teneffüs müziği ölçeklemesi Tk iş parçacığında. | `audio.py:467`, `recess_music.py:58` |
| D6 | **Kaçırılan ziller kullanıcıya görünmüyor.** "uyarı" seviyesi yalnız günlüğe gider, panel "Sistem hazır" der; günlük sayfası mesaj alanını göstermez. | `app.py:2266,1825` |
| D7 | `_stop_audio` yetkisiz (salt görüntüleme İstiklâl Marşı'nı kesebilir); PIN sıfırlama yolu belgesiz; yönetici oturumu kilitlenmiyor; yönetim merkezi/profil yöneticisi `_require_permission` çağırmıyor. | `app.py:2033,427,449` |
| D8 | Cihaz kutuları serbest metin; ön kontrol kendini yenilemiyor (USB çekilince "Sistem hazır"); `preparation_enabled` iki efendili; Pardus'ta AppIndicator yoksa tepsi "kullanılabilir" sanılıp çarpı pencereyi kaybediyor. | `dialogs.py:588,934`, `defaults.py:262`, `app.py:2391` |
| D9 | `OkulZiliApp` hiçbir unittest'te örneklenmiyor; kurulum doğrulama betiği zaman aşımına düşen öz-testi başarılı sayıyor. | `tools/verify-windows-install.ps1:26` |
| D10 | **deb dosya çakışması:** `vendor/packaging` sistemin `dist-packages/packaging/` yoluna yazılıyor; Debian `python3-packaging` ile dpkg çatışır (Conflicts/Replaces yok). | `tools/build_deb.py:64`, `control:6` |
| D11 | **tzdata örtük bağımlılık:** pyproject/CI/vendor'da yok; Windows paketi yalnız derleme makinesindeki 3.12'de tesadüfen kurulu olduğu için çalışıyor; temiz makinede ön kontrol "Saat dilimi verisi bulunamadı" kritik verir. | `preflight.py:47` |
| D12 | **Derleme ortamı örtük:** `build.ps1` PATH'teki python'a bağlı (bu makinede 3.11 çıplak, .venv 3.13 PyInstaller'sız); CI yalnız 3.12; vendor/pip customtkinter sürümü sabitlenmemiş. | `packaging/windows/build.ps1:7` |
| D13 | **Inno görev kaydı yükseltilmiş hesapta:** `runasoriginaluser` yok → UAC'ye kimlik giren hesaba yazılır, öğretmen oturumunda otomatik başlatma çalışmaz; yerinde yükseltmede çalışan uygulama durdurulmuyor. | `okul-zili.iss:54`, `install-task.ps1:7` |
| D14 | Yedek geri yükleme atomik değil (sesler tek tek değişir, ayar en son); sentez ses dosyaları atomik yazılmıyor; ağ importu denetimi yalnız `import` düğümlerine bakıyor. | `backup.py:107`, `sound_assets.py:268`, `test_packaging.py:120` |
| D15 | Belge bayatlığı: README ilk kurulum satırı 0.7.1 ile çelişiyor; KURULUM/BAGIMLILIKLAR var olmayan `vendor-windows`/.whl anlatıyor; uv.lock 0.6.0; PLAN.md 2.2 "telifli müzik paketlenmeyecek" 0.6.0 kararıyla çelişiyor; `src/zilsesleri` ham kayıtlar NOTICE/SES-KAYNAKLARI'nda yok; cffi/tzdata/Roboto lisansı eksik; iki WAV (`meb-ogretmen.wav`, `meb-ogrenci-teneffus.wav`, 8 MB) kodda kullanılmadan pakete giriyor. | çeşitli |

> **Durum (04.09.2026):** Faz 6–8 `claude/faz6-saglik-duzeltmeleri` dalında
> uygulandı; 219 test + altı arayüz öz-testi + gerçek uygulama duman testi
> geçiyor. Saha adımları (Pardus VM kapısı, standart kullanıcı + ayrı yönetici
> hesabıyla Windows kurulumu, USB kart çekme) hâlâ açık.

### Faz 6 — Zil motoru bütünlüğü (D1–D5)
- [x] **6.1 Olay kimliği kural adından bağımsız.** `BellEvent.create` kimliği
  yalnız tarih/saat/tür/ses/oturum/sıra ile türetir. `RunState` kimlik
  sürümü taşır; eski sürümle yazılmış durum dosyası ilk turda sessizce
  eşitlenir (geçmiş olaylar bir kez tamamlandı sayılır, tek bilgi kaydı) —
  yükseltme sonrası sahte "kaçırıldı" yağmuru olmaz.
- [x] **6.2 Kural çözümü: temel kural + tören katmanı.** Temel program
  tarihe özel > sınav > telafi > kısaltılmış > tatil > haftalık sırasıyla
  seçilir; **tüm** eşleşen tören kuralları bu programın üzerine bindirilir
  (aynı saat/sıra anahtarındaki olayı değiştirir). Böylece aynı gün iki tören
  çalar, tatilde yalnız tören çalar, kısaltılmış gün + tören kısaltılmış
  kalır, telafi + tören telafi programını korur. Öğretim yılı kâhini ve
  öncelik testleri yeni semantiğe göre güncellenir.
- [x] **6.3 RunState dayanıklılığı.** Yazma hatası `tick`'i kesmez (bellek
  sürer, tek kritik uyarı, sonraki yazımda yeniden dener); `completed`
  zaman damgalı sözlük olur ve 7 günden eski kayıtlar düşer (sözlüksel
  kırpma kalkar); yazım fsync'li; okunamayan dosya karantinaya alınıp
  uyarılır; aynı tur içinde aynı kimlik ikinci kez çalmaz.
- [x] **6.4 Meşgul penceresi.** Zamanlayıcı ya da elle yayın çalarken vadesi
  gelen olayın gecikmesi çalma bitişinden ölçülür; uzun tören/AFAD kaydı
  sonrası tolerans içinde çalar, kaçırılmaz.
- [x] **6.5 Duraklatma semantiği.** Duraklatılmışken vadesi gelen ziller
  "duraklatma nedeniyle çalınmadı" olarak işaretlenir; sürdürünce sahte
  uyku uyarısı ve yığılma olmaz.
- [x] **6.6 Ses düzeyi önbelleği.** Ölçeklenmiş kopya dosya/mtime/yüzde
  anahtarıyla bir kez üretilir, açılışta arka planda ısıtılır; teneffüs
  müziği ölçeklemesi işçi iş parçacığına taşınır.
- [x] **6.7 Küçükler.** Oturum çakışması öğrenci zili payını hesaba katar;
  `HH:MM:SS` kabul edilir; v6→v7 ayrıştırmasında `AttributeError`
  karantinaya düşer; sentez ses dosyaları atomik yazılır.

### Faz 7 — Görünürlük, yetki ve arayüz (D6–D9)
- [x] **7.1** Kaçırılan/bekletilen/sessize alınan zil ve uyku uyarıları
  panelde "UYARI" satırı + tepsi bildirimi; sistem durumu "Uyarı var";
  "Uyarıları onayla" ikisini de temizler.
- [x] **7.2** Olay günlüğü sayfası mesaj ve olay adını gösterir.
- [x] **7.3** Sesi durdurma `gunluk_eylem` yetkisi ister (tepsi dahil, ana
  iş parçacığına aktarılır).
- [x] **7.4** Üst çubukta **Kilitle** düğmesi (yetkili rol → salt görüntüleme);
  "PIN unutuldu" yolu SORUN-GIDERME'de belgelenir.
- [x] **7.5** Cihaz kutuları salt seçim; ön kontrol beş dakikada bir arka
  planda yenilenir (cihaz kaybı panelde görünür).
- [x] **7.6** `preparation_enabled` tek efendi: genel ayar kaydı oturum
  bayraklarını yalnız anahtar değiştiyse yazar.
- [x] **7.7** Linux'ta çarpı pencereyi görev çubuğuna küçültür (AppIndicator
  güvenilmez); SORUN-GIDERME "pencere kayboldu" maddesi. *(06.12.2026, H1:
  "güvenilmez" görünümünün kök nedeni GLib döngüsünün hiç dönmemesiydi;
  döngü artık Tk'den pompalanıyor. Linux'ta çarpı küçültme/kapatma sorar;
  bkz. "Harici inceleme".)*
- [x] **7.8** Yetki boşlukları: yönetim merkezi ve profil yöneticisi
  `_require_permission`; Sesler sayfası tören düğmeleri `_apply_permissions`
  kapsamında; elle çalmada "meşgul" sonucu uyarı seviyesi; ses testi işaret
  dosyası yazılamazsa pencere yine kapanır; bozuk `profiller.json` üzerine
  yazılmaz (karantina + kritik uyarı).
- [x] **7.9** Tepsi ve yaşam döngüsü: ikinci başlatma `_show_window` kullanır;
  duraklatma tepsi başlığında kalır; `main()` istisna yolunda tepsi durur;
  yedek geri yükleme `_apply_config` ile ve başlık güncellenir;
  `CloseHandle` argtypes.
- [x] **7.10** Kurulum doğrulama betiği zaman aşımını başarısızlık sayar;
  `--tepsi-kontrol` bekçisi sıfır dışı kodla çıkar.

### Faz 8 — Paketleme, derleme ve belge (D10–D15)
- [x] **8.1** deb: gömülü kütüphaneler `/usr/lib/okul-zili/vendor` altına,
  başlatıcı `PYTHONPATH` verir; `python3-packaging` çakışması kalkar;
  `md5sums` + `Installed-Size`; `build-deb.sh` aynı düzen.
- [x] **8.2** `tzdata` açık bağımlılık (pyproject, CI, deb Depends, spec
  `collect_data_files("tzdata")`) + paketleme testi.
- [x] **8.3** `build.ps1` Python 3.12'yi zorunlu kılar ve bağımlılıkları
  önden denetler; EXE/kurucuya sürüm bilgisi; `customtkinter==5.2.2`
  sabitlemesi + vendor sürüm eşitliği testi.
- [x] **8.4** Inno: görev kaydı `runasoriginaluser`; `install-task.ps1`
  `USERDOMAIN\USERNAME`; yükseltme öncesi çalışan uygulama
  `PrepareToInstall` ile durdurulur.
- [x] **8.5** CI matrisi Ubuntu 3.10/3.11/3.12 + Windows 3.12.
- [x] **8.6** Ağ denetimi metin taraması (curl/wget/Invoke-WebRequest/ftplib/
  smtplib/xmlrpc/`importlib`+urllib); `webbrowser` MIMARI'de belgelenir.
- [x] **8.7** Lisanslar: tzdata, cffi, Roboto; BAGIMLILIKLAR tablosu.
- [x] **8.8** Yedek geri yükleme atomik (önceki dosyalar anlık kopyada; kayıt
  düşerse geri alınır); arşiv boyut sınırı.
- [x] **8.9** Belgeler: README, KURULUM, BAGIMLILIKLAR, MIMARI, GEREKSINIM,
  KULLANIM, SORUN-GIDERME, SES-KAYNAKLARI/NOTICE (`src/zilsesleri`),
  PLAN.md 2.2 notu, CLAUDE.md derleme notu, `.gitignore`, SURUM-NOTLARI
  "yayımlanmamış" bölümü, `uv.lock` yeniden üretimi.

**Karar bekleyenler (uygulanmadı, proje sahibine ait):** kodda kullanılmayan
iki WAV'ın (`meb-ogretmen.wav`, `meb-ogrenci-teneffus.wav`; paket başına
8 MB) paketten ve depodan çıkarılması — 11.08 "ses dosyaları silinmez"
kararıyla çeliştiği için dokunulmadı; `src/zilsesleri` ham MEB/CB/AFAD
kayıtlarının herkese açık depodan çıkarılması (telif notu 8.9'da eklendi,
dosyalar duruyor); MEB indirme yolunun (`official_url` taşıyan ses yok,
fiilen ölü kod) kaldırılması; yönetici oturumu için otomatik kilit süresi;
çok günlük sınav/tarihe özel kuralın hafta sonunda da çalması.

### Üçüncü denetim (27.11.2026, sürüm 0.9.1) — yerel ağ paneli öncesi

**Kapsam:** PLAN.md Faz 3'teki iki madde ("yetkilendirilmiş yerel ağ web
arayüzü", "tamamen çevrimdışı metinden sese anons") için ön değerlendirme.
PLAN.md bu fazı "ayrı tehdit modeli, yetkilendirme ve lisans incelemesi"
şartına bağlar; bu bölüm o incelemenin kaydıdır. **Faz 9 ve Faz 10
uygulandı (28.11.2026). Faz 11 main'e birleştirildi (29.11.2026, #16);
Faz 9–11 ve harici inceleme düzeltmeleri 0.9.2 sürümünde toplandı
(06.12.2026). Okul ağına açma gerçek ağda, gerçek UAC ve güvenlik duvarı
kuralıyla henüz denenmedi — ayrıntı Faz 11 başlığında. Faz 12 henüz
uygulanmadı.**

**Yöntem:** 250 birim testi (Python 3.12, tamamı geçti, 68 sn). Dört
denetçi mevcut kodu (ses, zamanlayıcı/durum, arayüz köprüsü/yetki,
test/paketleme) sahte ses arka ucu ve sahte saatle yük altında sınadı;
her bulgu ikinci bir incelemeci tarafından çürütülmeye çalışıldı. Aşağıda
yalnız doğrulananlar ve düzeltilmiş önem dereceleri yer alır. Gerçek ses
çalınmadı, depo dosyalarına dokunulmadı.

**Genel hüküm:** Zil motoru tek yerel kullanıcı için sağlamdır. Çalma
kilidi 24 çalan + 8 durduran iş parçacığıyla çift ses üretmedi ve her çıkış
yolunda bırakıldı; `RunState` ve `ayarlar.json` yazımları atomik kaldı
(32.000 eşzamanlı günlük kaydında bozuk satır yok); PBKDF2 yükü altında
zamanlayıcı turu gecikmedi; bozuk WAV'lar reddedildi. Zayıflıklar, kodun
**eşzamanlı ve uzak çağıran** varsayılmadan yazılmış olmasından doğuyor.

| # | Bulgu | Önem | Konum |
|---|---|---|---|
| U1 | `LoginThrottle` atomik değil: bekleme denetimi ile hata kaydı ayrı çağrılar, kilit yok. 500 eşzamanlı istekte 500 deneme yapıldı, engellenen 0. Bugün yalnız yerel pencere çağırdığı için etkisiz; ağa açılınca kaba kuvvet sınırı fiilen kalkar. | Yüksek | `auth.py:160-216` |
| U2 | Nöbetçi PIN'i en az 4 hane; mevcut kısıtlamayla ağdan günde ~288 deneme → tüm uzay ~35 günde taranır. Panelin ihtiyaç duyduğu `gunluk_eylem` yetkisi tam bu PIN'de. | Yüksek | `auth.py:106` |
| U3 | Tatbikat/tören onayı yalnız arayüz sarmalayıcısında; `_manual_play` her ses kimliğini onaysız çalar (deprem/yangın alarmı dâhil), bilinmeyen kimlikte yedek bip öter. | Yüksek | `app.py:1231-1250`, `app.py:2362` |
| U4 | Kısıtlama sayacı rol bazlı ve tek dosyada: ağdan yanlış parola gönderen biri yerel yönetici girişini 300 sn'lik beklemeye sokar; iki örnek birbirinin sayacını siler. | Orta | `auth.py:186-209` |
| U5 | Meşgul penceresi yalnız zamanlayıcı turunun **gördüğü** yayını korur: yayın son tur ile zil vadesi arasında (≤1 sn) başlarsa zil 90 sn sonra "kaçırıldı" sayılır. | Orta | `scheduler.py:355-378` |
| U6 | Ardışık yayınlar zilleri süresiz bekletir; zincir bitince bekleyen ziller art arda çalar (deneyde dört zil peş peşe). Pencereye üst sınır yok. | Orta | `scheduler.py:378-382` |
| U7 | `ConfigRepository.save` eşzamanlı çağrıya dayanıksız: sabit `.tmp` adı, kilit yok; Windows'ta sarmalanmamış `PermissionError` `_apply_config`'in yakalamadığı yoldan çıkar. Dosya bozulmuyor, ama değişiklik kaybolabiliyor. | Orta | `config.py:160-175` |
| U8 | PCM16 olmayan (8/24/32 bit) WAV doğrulamadan ve içe aktarmadan geçiyor; ses düzeyi %100 değilse zil yerine yedek bip çalıyor. | Orta | `audio.py:67-78`, `audio.py:503`, `sound_catalog.py:79-88` |
| U9 | Açılıştaki giriş penceresi kapanana kadar Tk ana döngüsü dönmüyor; başka iş parçacığından `root.after()` `RuntimeError` veriyor. Listedeki, bugün de geçerli tek arayüz kusuru. | Orta | `app.py:3345-3358` |
| U10 | "Bugün zil çalma" ve "duraklat" aç/kapa mantığında: aynı niyetle gelen iki istek birbirini geri alır (200 denemenin 200'ünde). Erteleme toplamı sınırsız: 30 ertelemeyle zil ertesi güne kayıyor, 33'te sessizce kayboluyor. | Orta | `app.py:2401-2444`, `scheduler.py:338-346` |
| U11 | Çevrimdışı ilke testi sunucu modüllerini (`http.server`, `socketserver`, `ssl`) yakalamıyor; kaynak taraması ve `build_deb.py` yalnız üst düzey `*.py` görüyor (alt paket hem testten kaçar hem .deb'e girmez). | Orta | `test_packaging.py:194-206`, `tools/build_deb.py:67` |
| U12 | `test_permissions` yalnız `OkulZiliApp` içindeki 18 adlı metotta çağrının varlığını arar; yeni bir uzak giriş noktasını yakalayamaz. 250 testin yalnız 3'ü gerçek iş parçacığı kullanıyor. | Orta | `tests/test_permissions.py:46-70` |
| U13 | `stop()` neyi durdurduğunu bilmiyor: o an çalan ne ise (İstiklâl Marşı, planlı zil, başkasının anonsu) keser; kesilen planlı olay "bilgi" düzeyinde tamamlandı sayılır, yeniden çalmaz. Ayrıca kilit alımı ile bayrak temizliği arasına düşen durdurma kaybolur. | Düşük (bugün) / panelde tasarım kararı | `audio.py:481-487`, `audio.py:555-561`, `scheduler.py:535` |
| U14 | Düşük: `playback_timeout_seconds` başlıktaki kare sayısına tavansız güvenir; `AlertLedger` kilitsiz ve 8 kayıtla sınırlı (yinelenen uyarı gerçek "kaçırılan zil"i panelden iter); `verify()` tanımsız profilde anında döner; `is_device_available` istisnası yedek bip zincirini atlar; teneffüs müziğinde sabit adlı geçici dosya çakışması. | Düşük | `audio.py:98-111`, `alerts.py:31-87`, `auth.py:114` |

**Çürütülen iddialar:** "uzun anons zili kaçırır" (turun gördüğü yayında
meşgul penceresi tasarlandığı gibi çalışıyor — kalan dar yarış U5);
"PBKDF2 seli zili geciktirir" (ölçümde tur süresi değişmedi); "komut seli
bildirim kuyruğunu taşırır" (kanıtlanamadı).

**Düşünülmemiş hususlar (plana giren kararlar):**

- *Tarayıcı kaynaklı saldırı:* yöneticinin tarayıcısında açık herhangi bir
  web sayfası panele istek gönderebilir (CSRF) ya da alan adı oyunuyla
  paneli okuyabilir (DNS rebinding). Saldırganın okul ağında olması
  gerekmez. Önlem: yalnız POST, oturuma bağlı belirteç, `Origin` ve `Host`
  başlığı denetimi.
- *Parola:* yerel PIN ağdan hiç kabul edilmez; panelin ayrı, uzun parolası
  ve ayrı deneme sayacı olur (U1, U2, U4).
- *Alarm sesleri:* deprem/yangın/siren ve tören sesleri panelde varsayılan
  olarak hiç sunulmaz (panik riski, U3).
- *Durdurma ve susturma:* tören ya da ikaz çalarken uzaktan durdurma ayrı
  onay ister; "zilleri duraklat" panelden sunulmaz (unutulan duraklatma
  ertesi gün zilsiz okuldur); susturma/erteleme açık hedef durumla ve
  üst sınırla çalışır (U10, U13).
- *Sınav ve tören:* sınav penceresinde ve tören sırasında uzaktan anons
  varsayılan olarak reddedilir, açık onayla aşılır.
- *Geri dönüş ve yedek:* panel ayarı `ayarlar.json`'a girmez. Şema v8'e
  yükseltilirse eski sürüm dosyayı tanımayıp tüm zil programını varsayılana
  döndürür; paylaşım yedeği (`.okulzili`) de panel ayarını başka okula
  taşır. Ayrı dosya (`uzak-erisim.json`) ikisini birden çözer; dosya
  okunamıyorsa panel kapalıdır.
- *KVKK:* serbest anons metni öğrenci adı içerebilir. Metin günlüğe
  yazılmaz (yalnız uzunluk), üretilen ses önbelleğe girmez ve çalınınca
  silinir, metin alanı tarayıcıya kaydedilmez, şablonlar ad içermeyen
  kalıplardır.
- *Hesap verebilirlik:* elle çalma bugün kim/hangi ses bilgisini günlüğe
  yazmıyor. Panel eylemleri ayrı denetim izine (zaman, hesap etiketi,
  istemci adresi, eylem, sonuç) yazılır; destek için dışa aktarımda adres
  ve metin maskelenir.
- *Görünürlük:* panel açıkken yerel pencerede kalıcı rozet, son uzak eylem
  satırı, tepside bildirim ve tek tıkla acil kapatma.
- *Paketli exe:* penceresiz derlemede `http.server`'ın varsayılan günlüğü
  `sys.stderr` olmadığı için her isteği düşürür; günlük yolu ezilmeli ve
  `--panel-kontrol` öz-testi eklenmeli. Windows'ta kapı çakışması
  algılanmaz (`SO_EXCLUSIVEADDRUSE` gerekir). `ThreadingHTTPServer`'da
  zaman aşımı, bağlantı ve gövde sınırı yoktur.
- *Güvenlik duvarı:* kurucuda kural yok; kuralı kurucu değil uygulama
  yazıp silmeli (otomatik başlatmadaki tek kod yolu deseni), yalnız
  Özel/Etki alanı profili ve yerel alt ağ için. Kaldırmada kural da silinir.
- *Güvenlik güncellemesi:* ağa açılan hizmet gömülü Python ile yalnız yeni
  sürümle yamalanır; `surum.json`'a "en düşük güvenli sürüm" alanı.
- *Çevrimdışı beyanı:* "ağa yalnız üç istisnayla çıkar" cümlesi MIMARI,
  CLAUDE.md, README ve sitede yazılı; giden/gelen ayrımıyla tek kanonik
  "Ağ kullanımı" bölümüne çevrilmeli.
- *Metinden sese:* Piper pakete gömülemez (motor GPL-3.0; Türkçe ses
  modelinin lisansı ticari olmayan/araştırma kısıtlı — web kaynaklarından
  doğrulandı, hukuki görüş değildir). Windows OneCore "Tolga" bu makinede
  var ve dosyaya sentez ~1 sn; her Windows kurulumunda bulunmayabilir,
  yokluğu algılanmalı. Pardus'ta `espeak-ng` robotik ve kurulu olduğu
  belirsiz. SAPI `<` ile başlayan metni komut sayıyor (doğrulandı): metin
  temizlenmeli ve `SVSFIsNotXML` bayrağı kullanılmalı. Boş metin 0 kareli
  WAV üretir ve okulda yedek bip duyulur: çalmadan önce süre doğrulaması.
- *Sahada doğrulanmamış:* MEB okul ağında vekil ayarının yerel adresi
  kesip kesmediği, Wi-Fi istemci yalıtımı, akıllı tahta/idare VLAN ayrımı.
  SAHA-KABUL.md'ye "öğrenci Wi-Fi'ındaki telefondan sayfa açılıyor mu"
  denemesi eklenir; açılıyorsa IP sınırlaması o okulda fiilen şarttır.

### Faz 9 — Zemin sağlamlaştırma (panelden bağımsız, önce bu)

Panel hiç yapılmasa da değerli; her madde birim testiyle gelir.

**28.11.2026: dokuz madde uygulandı** (`faz-9-zemin-saglamlastirma` dalı;
250 → 364 test, tamamı geçiyor; her iz bağımsız incelemeden geçti, bulunan
16 inceleme bulgusu kapatıldı). Açık kalanlar: U2 (4 haneli nöbetçi PIN'i)
ve U4'ün ağ yarısı Faz 10.4'teki ayrı panel parolasıyla çözülecek; U3'ün
asıl kısmı (alarm onayının hizmet katmanına inmesi) Faz 10.1'de; ffmpeg
dönüştürme yolu bu makinede ffmpeg olmadığı için yalnız sahte süreçle
sınandı (Pardus sanal makinesinde doğrulanmalı); paketli exe öz-testleri
koşulmadı.

- [x] **9.1** `LoginThrottle`: kilit, tek adımda "dene ve kaydet", yazımda
  benzersiz geçici dosya (U1, U4).
- [x] **9.2** `ConfigRepository.save`: süreç içi kilit, benzersiz geçici
  ad, temizlik hatasının `ConfigError`'a sarılması (U7).
- [x] **9.3** Ses biçimi: `validate_wave` PCM/16 bit/1–2 kanal/8–48 kHz ve
  azami süre denetler; içe aktarma 16 bit dışını dönüştürme yoluna sokar;
  zaman aşımı her durumda tavanlıdır (U8, U14).
- [x] **9.4** Çalma kimliği: `play()` kuşak numarası üretir, `stop()` kilit
  altında bayrak kurar ve neyi kestiğini döndürür; kayıp durdurma kapanır
  (U13).
- [x] **9.5** Meşgul penceresi: pencere başlangıcı kilidin alındığı andan
  ölçülür (U5); pencereye üst sınır ve "bekleyen ziller topluca çalmaz"
  kuralı (U6).
- [x] **9.6** Erteleme: olay başına ve toplamda üst sınır; susturma ve
  duraklatma açık hedef durumlu yöntemler (U10).
- [x] **9.7** Açılış: giriş penceresi beklenirken diğer iş parçacıklarının
  `root.after` çağrıları güvenli kuyruğa alınır (U9).
- [x] **9.8** Eşzamanlılık testleri: çalma/durdurma, erteleme/susturma,
  ayar kaydı ve giriş denemesi için gerçek iş parçacıklı testler (U12).
- [x] **9.9** `test_packaging` ve `build_deb.py` alt paketleri özyinelemeli
  tarar; sunucu modülleri yasak listeye girer (U11).

### Faz 10 — Hizmet katmanı ve yalnız bu bilgisayarda panel

**28.11.2026: beş madde uygulandı** (`faz-10-yerel-panel` dalı, Faz 9'un
üzerine; dört iz: hizmet katmanı, panel ayarı/parolası, panel sunucusu,
uygulama tümleşimi + belgeler). 364 → 595 test, tamamı geçiyor (Python
3.12, Windows; 1 atlanan POSIX izin testi); kaynak koddan `--panel-kontrol`,
`--arayuz-kontrol` ve `--gozetimsiz-kontrol` çıkış kodu 0. U2, U3 ve
U4'ün ağ yarısı bu fazla kapandı.

**28.11.2026, bağımsız inceleme turu** (güvenlik, eşzamanlılık, doğruluk;
13 bulgu, hepsi yeniden üretildi ve kapatıldı; 595 → 627 test):

- Günlük hız sınırı iki kovaya ayrıldı; denenmiş giriş ve çıkış sınırsız
  yazılıyor (404/421 seli giriş izini bastıramıyor).
- Tek adresten süren hatalı giriş ayrı kritik uyarı üretiyor (art arda 8.
  hata, sonra her 12 hatada bir): 127.0.0.1'in üstel beklemesi genel
  kilide hiç ulaşamıyordu. Belgelerdeki "5 dakika kilitler" cümlesi
  gerçek davranışa göre düzeltildi.
- Yerel yönetici penceresine "Giriş kilidini sıfırla" düğmesi.
- Başlık bloğu için 3 sn süre (toplam 10 sn), bağlantı sınırında kısa 503.
- Çift tıklama koruması yalnız zil ve ertelemede; "Sesi durdur" ve
  susturma artık hiç yutulmuyor.
- Panel parolasında kolay tahmin edilebilirlik denetimi (gömülü, çevrimdışı;
  yaygın sözcük, okul adı, klavye/sayı dizisi, yineleme, yıl).
- Oturum kuşağı: parola değişirken doğrulanmakta olan giriş oturum alamıyor.
- Durdurmada bekleyen işleyiciler Windows'ta da ~0,5 sn içinde sonlanıyor.
- Olay günlüğü sayfası `eylem` ve panel kayıtlarını Türkçe ve ayrıntılı
  gösteriyor; günlüğe yazılan her olay adının etiketi testle denetleniyor
  (önceden etiketsiz kalmış olaylar da tamamlandı).
- `remote_panel.py`'de giden bağlantı açan çağrılar AST ile denetleniyor;
  tek istisna öz-testin geri döngü bağlantısı (`_loopback_connect`).

**28.11.2026, son yeniden denetim** (4 bulgu, hepsi yeniden üretildi ve
kapatıldı; 627 → 642 test, tam takım iki kez geçti):

- Giriş uyarıları adres döndürerek atlatılıyordu (127.0.0.0/8 içinde adres
  değiştirip 6 sn tempoyla günde ~14.000 uyarısız tahmin). Geri döngü
  adresleri artık tek deneme anahtarıdır (`throttle_key`); ayrıca adresten
  bağımsız, başarılı girişle sıfırlanmayan 24 saatlik sayaç eklendi: 20.
  hatada kritik uyarı, sonraki her hatada 5 dk kilit (en çok ~12
  tahmin/saat). Aynı senaryo artık 915 sn'de 150 değil 14 deneme yapabiliyor.
- Okuma süresi (3 sn) gövdeyi de kapsıyor ve POST gövdesi ucuz
  denetimlerden (uzunluk, yol, içerik türü, kaynak, oturum çerezi) sonra
  okunuyor: başlığı tamam, gövdesi gelmeyen 16 bağlantı yuvaları 10 sn
  değil 3 sn tutuyor.
- Günlükte üçüncü kova: oturum içi ret (`panel_ses_reddi`) oturumsuz
  "bekle" seliyle bastırılamıyor.
- Parola eleği: rakam/simgeli yazım (`p@ssw0rd`), sütun/çapraz klavye
  yürüyüşleri, üçlü diziler ve parola içi yineleme de reddediliyor. Elek
  sözlük değildir; "Öner" düğmesinin öne çıkarılması kararı proje sahibinde.

Bilerek YAPILMAYANLAR ve açık kalanlar:

- Yerel ağa açma, IP izin listesi, arayüz seçimi, güvenlik duvarı kuralı,
  risk onayı, "tüm oturumları kapat" düğmesi, son uzak eylem satırı ve
  tepsi bildirimi: Faz 11. Panel yalnız `127.0.0.1`'i dinler;
  `remote_access.ALLOWED_BIND_HOSTS` Faz 11'in genişleteceği tek noktadır.
- Ayrı denetim izi dosyası ve adres maskeleme (11.6), yayın kapısı (11.7):
  yok. Panel eylemleri mevcut `okul-zili.jsonl` günlüğüne `eylem` kaydı
  olarak yazılıyor.
- Metinden sese anons: Faz 12, dokunulmadı.
- README, SECURITY.md, SAHA-KABUL.md ve okulapp.org site metinlerindeki
  "ağa yalnız üç istisnayla çıkar" cümlesi GÜNCELLENMEDİ (11.8); kanonik
  tanım MIMARI.md "Ağ kullanımı" ve CLAUDE.md'dedir. Yayından önce
  eşitlenmeli. *(Sonradan: depo belgeleri Faz 11'de, site metinleri 0.9.2
  yayınında eşitlendi — 11.8.)*
- Paketli (PyInstaller) exe derlenmedi: `build.ps1` zincirindeki
  `--panel-kontrol` adımı ve paket içi varlık yolu (`assets/panel`) ilk
  derlemede doğrulanacak. ~~Linux `.deb` doğrulama betiğine
  (`verify-linux-install.sh`) ve `verify-windows-install.ps1`'e
  `--panel-kontrol` eklenmedi.~~ *(06.12.2026, H6: iki betiğe de eklendi.)*
- Python 3.10/3.11 ve Linux'ta koşulmadı (bu makinede yalnız 3.12/Windows);
  CI doğrulayacak. Linux'ta `SO_REUSEADDR` yolu ve 0o600 izni CI'da.
- Yeni pencereler (`PanelSettingsDialog`, `PanelPasswordDialog`) yalnız
  gizli pencereli duman testiyle denendi; gerçek ekranda görsel kabul ve
  tarayıcıdan uçtan uca kullanım proje sahibinde.
- İnceleme kararı bekleyen: "Seçili sesi dinle" ve kurulum ses testi
  tören/tatbikat sesini onay penceresi göstermeden `confirmed=True` ile
  çalıyor (görünür davranış değişmesin diye); U3'ün yerel yarısını tam
  kapatmak için bu iki çağrıya onay eklenebilir.
- ~~Önceden var olan, kapsam dışı: hazırlanmış bir yedek içe aktarımda veri
  dizinindeki diğer korunan dosyaları (`profiller.json`,
  `giris-denemeleri.json`, `calisma-durumu.json`) ezebilir; yalnız
  `uzak-erisim.json` için kapatıldı.~~ *(06.12.2026, H5b: kapatıldı —
  yedek yalnız `sesler/<ad>.wav` taşır, ses dışı girdi yedeği reddeder.)*
- Bilinen sınırlar (MIMARI'de yazılı): panel girişi ve bağlantı yuvaları
  yerel hizmet reddine açık (ortak sayacı besleyen yerel süreç doğru
  parolayı bileni de bekletir, günde 20 hatadan sonra her denemesiyle
  girişleri 5 dk kilitler; 16 bağlantıyı 3 sn'de bir yenileyen süreç
  sayfayı kilitler) — zil motoru etkilenmez, kritik uyarı ve "Giriş
  kilidini sıfırla" vardır. Günde 20'den az hatalı deneme kritik uyarı
  üretmez (yalnız günlükte görünür). Çerez kapıya göre ayrılmıyor;
  bağlantı şifresiz.
- **Faz 11'de ele alındı (28.11.2026):** adres başı bağlantı sınırı (4),
  adresin yalnız kendini kilitlemesi ve "tanınan adres" muafiyeti aşağıdaki
  11.1/K6 maddesindedir; parola denetim listesi ağ erişimine göre yeniden
  DEĞERLENDİRİLMEDİ (açık kaldı). Özgün not:
- **Faz 11'den önce ele alınacak (inceleme notu):** adres başı bağlantı
  sınırı; giriş beklemesinin yalnız adrese bağlı olması (NAT/ortak adres
  arkasında bir kişi herkesi bekletir — ek etken ya da daha düşük tavan);
  24 saatlik sınırın (20 hata → her hatada genel kilit) ağda bir kişinin
  herkesi kilitlemesine izin vermesi;
  parola denetim listesinin ağ erişimine göre yeniden değerlendirilmesi.
- Yeni "Giriş kilidi" satırı ve parola penceresindeki yeni ipucu metni
  yalnız gizli pencereli duman testiyle denendi (düğmeler pencereye
  sığıyor); görsel kabul proje sahibinde.

- [x] **10.1** Tk'siz `services.py`: zil çal, kayıtlı anons, durdur,
  sustur, ertele, durum anlık görüntüsü. Rol çağırandan gelir
  (`auth.is_action_allowed`), pencere açılmaz; `app.py` aynı katmanı
  kullanır. Çalınabilir sesler sabit izin listesinden seçilir (U3).
- [x] **10.2** `test_permissions` hizmet katmanını da denetler (U12).
- [x] **10.3** `remote_panel.py` (dördüncü bilinçli ağ istisnası, **gelen**
  bağlantı, varsayılan kapalı, tembel import): `ThreadingHTTPServer`,
  yalnız `127.0.0.1`. İstek zaman aşımı, 8 KB gövde sınırı, bağlantı
  sınırı, yalnız GET/POST, `Host`/`Origin` denetimi, oturuma bağlı
  belirteç, bellekte tutulan kısa ömürlü oturum (tekdüze saatle),
  `HttpOnly` + `SameSite=Strict` çerez, tüm çıktıda HTML kaçışı ve içerik
  güvenlik politikası, dış kaynak yok, günlük yolu ezilmiş.
- [x] **10.4** `uzak-erisim.json` (kendi şema sürümü, yedeğe girmez,
  okunamıyorsa panel kapalı) ve ayrı panel parolası (en az 10 karakter,
  PBKDF2, ayrı dosya), IP başına + genel deneme sınırı, aynı anda tek
  doğrulama.
- [x] **10.5** Testler: panel kapalıyken `http.server` yüklenmemiş ve
  dinleyen kapı yok; `Host`/CSRF/oturum/sınırlar; kapı çakışması;
  yedekte panel ayarı yok. `--panel-kontrol` öz-testi `build.ps1`
  zincirine eklenir. (Zincir adımı yazıldı ve PowerShell 5.1 ayrıştırıcısından
  geçti; paketli exe üzerinde ilk derlemede koşacak.)

### Faz 11 — Yerel ağa açma

**Durum (28.11.2026):** kod ve belgeler yazıldı; tam test paketi Python 3.12
(Windows) ile geçiyor. `[x]` "kod yazıldı ve otomatik testle sınandı"
demektir; aşağıdaki "Doğrulanmayanlar" listesi kapanmadan sürüm
yayımlanmaz.

- [x] **11.1** Erişim kapsamı (üç durumlu ayar): **Yalnız bu bilgisayar**
  (varsayılan) · **Yalnız listedeki adresler** (tek adres ya da alt ağ;
  boş listeyle kaydedilemez; en çok 64 girdi) · **Yerel ağdaki tüm
  cihazlar**. IP sınırlaması isteğe bağlıdır, parolanın yerine geçmez. Özel
  ağ dışı adresler her kipte reddedilir; bu kuralı kapatan ayar yoktur.
  Yalnız soketin karşı adresi kullanılır, iletim başlıkları yok sayılır;
  IPv6 dinlenmez. Karar: "özel ağ" yalnız 10/8, 172.16/12, 192.168/16'dır;
  169.254/16 (otomatik adres) istemci, liste girdisi ve bağlanma adresi
  olarak reddedilir. Giriş sınırı ağa göre yeniden tasarlandı (adres başı
  bekleme; adres yalnız kendini kilitler; ağ kilidi tanınan adresleri ve bu
  bilgisayarı etkilemez; adres başı 4, ağ toplamı 12, toplam 16 bağlantı).
  `uzak-erisim.json` şema 2; şema 1 kayıpsız okunur.
- [x] **11.2** Bağlanma: yöneticinin seçtiği tek IPv4 arayüzü + her zaman
  127.0.0.1; adres kaybolursa ağ dinleyicisi kapanır, yerel dinleyici sürer,
  kritik uyarı çıkar ve 30 sn aralıkla yeniden denenir (`0.0.0.0`'a
  düşmez). `Host` izin listesi dinleyiciye göre.
- [x] **11.3** Risk bilgilendirmesi: paneli yalnız yerel yönetici açar;
  kapsam yerelden çıkarılırken aşağıdaki dokuz madde gösterilir ve açık
  onay istenir; onay (metin sürümü + zaman) `uzak-erisim.json`'a ve olay
  günlüğüne yazılır, metin sürümü değişince panel yerele düşer ve yeniden
  onay istenir. Aynı metin KULLANIM.md'dedir (eşitlik
  `tests/test_panel_docs.py` ile sınanır; tek kaynak
  `remote_access.RISK_ITEMS`). Onay denetim izine ayrı olayla
  (`panel_risk_onayi`, metin sürümüyle) yazılır. İnceleme sonrası
  (29.11.2026) 6. madde daraltıldı: "okul ağı dışından gelen bağlantılar
  her durumda reddedilir" cümlesi port yönlendirmenin zararsız olduğu
  izlenimini veriyordu (kaynak adresini çeviren modem/çift NAT/VPN'de
  bağlantı okul içinden gelmiş görünür). Sürüm yayımlanmadığı için metin
  sürümü 1 kaldı.
  - Bu özellik zil bilgisayarını okul ağındaki cihazlara açar; kapalıyken
    uygulama hiçbir bağlantı kabul etmez.
  - Bağlantı şifresizdir; aynı ağdaki teknik bilgisi olan biri parolayı
    görebilir. Panel parolasını başka hiçbir yerde kullanmayın.
  - Akıllı tahtalar ya da öğrenci/misafir Wi-Fi'ı aynı ağdaysa panel
    onlara da görünür: adres sınırlaması kullanın ve öğrenci ağındaki bir
    cihazdan sayfanın açılmadığını deneyin.
  - Adres sınırlaması ek engeldir, kimlik doğrulama değildir; adres taklit
    edilebilir.
  - Zil bilgisayarına ve izinli bilgisayarlara sabit adres verin (DHCP
    rezervasyonu); adres değişirse hem yer imi hem liste bozulur.
  - Modemde port yönlendirme yapmayın; uygulama internet adreslerini
    reddeder ama yönlendiren bazı cihazlar bağlantıyı okul içinden
    geliyormuş gibi gösterir.
  - Anonsta öğrencinin adını bir olayla birlikte anmayın; metin tüm
    okula yayınlanır.
  - Panel parolasını tarayıcıya kaydetmeyin; ortak bilgisayarda işiniz
    bitince çıkış yapın; görev değişikliğinde parolayı değiştirin.
  - Kullanmadığınız dönemde paneli kapatın; güncellemeleri izleyin.
- [x] **11.4** Güvenlik duvarı kuralını uygulama yazar/siler
  (`--guvenlik-duvari-kur <kapı>` / `--guvenlik-duvari-kaldir`; Özel/Etki
  alanı profili, yerel alt ağ, TCP, panelin kapısı, çalışan program);
  arayüz yükseltilmiş alt süreç başlatır; kaldırıcı siler; sistem
  kontrolünde "panel açık ama kural yok" ve tersi satırı; Linux'ta yalnız
  yönerge. İnceleme sonrası (29.11.2026): **önce kural, sonra dinleyici**
  — Windows'ta ağ dinleyicisi kural kesin olarak uygun olmadan açılmaz
  (Windows'un kendi "Güvenlik Uyarısı" penceresi ve onun yazacağı geniş ya
  da engelleyen kurallar oluşmasın); devre dışı / "engelle" / giden yönlü
  kural "uygun" sayılmaz; sorgu arayüz iş parçacığında çalışmaz. **K7'den
  bilinçli sapma:** "kapı değişince kural güncellenir" maddesi kendiliğinden
  yapılamaz (kural yazmak her seferinde Windows yönetici izni ister);
  uygulanan: kapı değişince ağ dinleyicisi kapanır, pencere güncellemeyi
  önerir, izin verilince yeni kapıda açılır — eski kapıda panel açık kalıp
  kural eski kapıda bekleyemez. **Doğrulanmadı:** gerçek UAC, gerçek
  `netsh add/delete`, kaldırıcı, gerçek Türkçe `netsh` çıktısındaki
  etkin/yön/eylem sözcükleri ve "eşleşen kural varken Windows uyarı
  penceresi çıkmaz" varsayımı (yalnız sahte alt süreçle sınandı).
  **Yapılmadı:** program adına Windows'un yazdığı başka adlı kuralların
  (geniş izin / engelleme) sorgulanıp uyarılması — SORUN-GIDERME'de elle
  silme yolu anlatıldı; otomatik algılama `netsh … show rule name=all`
  çıktısının (yüzlerce kural, yerelleştirilmiş) güvenilir ayrıştırılmasını
  gerektirir, sahadaki gözleme göre karar verilecek.
- [x] **11.5** Yerel görünürlük: kalıcı "Ağ paneli AÇIK" rozeti, panel
  adresi kutusu, son uzak eylem satırı, ilk uzak girişte uyarı ve tepsi
  bildirimi, tek tıkla kapatma, "tüm oturumları kapat". İnceleme sonrası
  (29.11.2026): son uzak eylem satırı şeridin ikinci satırına alındı ve
  sonuç başa yazıldı (dar pencerede kesilmiyor); aynı saniyede giren iki
  adres ayrı ayrı bildiriliyor; tek ağ kartlı bilgisayarda kablo çekilince
  adres kaybı algılanıyor ("okunamadı" ile "adres yok" ayrıldı).
  **Doğrulanmadı:** gerçek ekranda (1366×768) gözle denetlenmedi; gerçek
  kablo çekme denenmedi.
- [x] **11.6** Denetim izi ayrı dosyada (`denetim-izi.jsonl`, 1 MB × 3
  kuşak); parola ve serbest metin yazılmaz; dışa aktarımda adres
  maskelenir; yedeğe girmez, geri yüklemeyle ezilemez. İnceleme sonrası
  (29.11.2026): kimliği doğrulanmamış kayıtlar (bağlantı/istek retleri,
  başarısız girişler) AYRI dosyaya (`denetim-izi.jsonl.ret`, 500 KB × 2)
  alındı — ağdaki kimliksiz bir cihazın ret seli giriş/eylem kaydını
  14–28 saatte silebiliyordu; aynı kayıt saatte en çok 12 kez yazılıyor
  (fazlası özet satırı); ret kaydı kaynak adresini, ayar kaydı kapsamı /
  ağ adresini / liste satır sayısını taşıyor; risk onayı ayrı olay
  (`panel_risk_onayi`); dışa aktarım kodları Türkçeye çeviriyor. **Bilinen
  sınır:** parolayı bilen biri farklı eylem/sonuç birleşimlerini günlerce
  yineleyerek ana dosyayı yine yaşlandırabilir; "şu kadar gün saklanır"
  güvencesi verilmiyor (belgelerden "daha uzun süre saklanan" cümlesi
  çıkarıldı).
- [ ] **11.7** Yayın kapısı — **kısmen yapıldı.** Yapılan: panelden zil
  çalma "bugün zil çalma" açıkken, sınav penceresinde, korunan (tören /
  tatbikat / planlı anons) yayın çalarken ve okul saati dışında (ilk
  olaydan 60 dk önce … son olaydan 60 dk sonra) gerekçeli reddedilir;
  durum ve "sesi durdur" açık kalır; panel sayfası düğmeleri kapalı ve
  gerekçeli gösterir. Tören çalarken durdurma zaten Faz 10'dan beri
  panelden yapılamıyor (onay ve yönetici rolü ister; panel ikisini de
  gönderemez). **Yapılmayan:** "sonraki zile sığmayan anons için uyarı"
  (serbest anons Faz 12'nin işi; panelde süresi hesaplanacak anons yok);
  "zilleri duraklat" durumu kapıya dâhil değil; sınav bitiş anonsundan
  sonra pay yok. İnceleme sonrası (29.11.2026) iki açık kapatıldı: (1)
  zil bilgisayarının açtığı "bugün zil çalma" panelden kaldırılamıyor
  (kapı iki istekle aşılıyordu; panel yalnız kendi açtığını kaldırabilir);
  (2) sınav penceresi ertelemeyi hesaba katıyor (ertelenen bitiş anonsu
  çalana kadar sınav sürer). **Proje sahibine bırakılan:** panelden sınav
  anonsu ertelemenin tümüyle yasaklanması (şimdi erteleme sınırları içinde
  serbest; pencereyi uzatır, kısaltmaz).
- [ ] **11.8** Belgeler — **site metinleri dışında yapıldı.** Yapılan:
  MIMARI "Ağ kullanımı" (giden/gelen tabloları, "Yerel ağa açma", bilinen
  sınırlar), GEREKSINIM (OZ-NET-LAN-001…021), CLAUDE.md, README, KULLANIM
  ("Yerel ağ paneli" bölümü + yazdırılabilir tek sayfa), SORUN-GIDERME,
  SAHA-KABUL ("Yerel ağ paneli": kapalıyken dinleyen kapı yok; öğrenci
  ağından erişim denemesi), SECURITY.md, SURUM-NOTLARI. **Yapılmayan:**
  okulapp.org site metinleri (kılavuz sayfası, tanıtım) — sürüm
  yayımlanırken, sürüm rutininin 6. adımıyla birlikte yapılacak.

**Doğrulanmayanlar (0.9.2 bunlar açıkken proje sahibinin kararıyla
yayımlandı, 06.12.2026; sürüm notlarında saha uyarısı var, adımlar
SAHA-KABUL.md'de):**

- Gerçek ağ adresinde dinleme, başka bilgisayardan gerçek bağlantı,
  öğrenci/misafir ağından erişim denemesi (SAHA-KABUL "Yerel ağ paneli").
- Gerçek UAC onayı, gerçek `netsh add/delete`, standart kullanıcı
  hesabında yükseltme, "Ortak" ağ profili davranışı, kaldırıcının kuralı
  silmesi.
- Pencerelerin gerçek ekranda görünümü (yalnız gizli pencereyle sınandı);
  panel sayfasının gerçek tarayıcıda görünümü.
- `--arayuz-kontrol`, PyInstaller / `build.ps1` zinciri ve paketli exe
  üzerinde `--panel-kontrol` (yalnız kaynaktan koşuldu). *Kapandı:
  0.9.2 derlemesinde build.ps1 zinciri ve paketli exe'nin 11 öz-testi
  (`--arayuz-kontrol`, `--tepsi-kontrol`, `--panel-kontrol` dahil) geçti.*
- Python 3.10 / 3.11 ve Linux'ta test koşusu (yalnız Windows + 3.12'de
  koşuldu; CI'da görülecek).
- Tam test paketinin süresi ~160 sn'den ~350 sn'ye çıktı; nedeni
  ölçülmedi.
- "Önce kural, sonra dinleyici" sırasının dayandığı Windows davranışı
  (eşleşen izin kuralı varken "Güvenlik Uyarısı" penceresi çıkmaz; kural
  yokken çıkar) ve tek ağ kartlı bilgisayarda kablo çekilince adresin
  tablodan düşmesi/işaretlenmesi: ikisi de bu geliştirme ortamında
  denenemedi (127.0.0.1 dışında dinlemek ve kural yazmak yasak) —
  SAHA-KABUL C, D ve G adımlarına eklendi.

**Faz 11 incelemesinden Faz 12'ye / proje sahibine kalan notlar
(29.11.2026):**

- **24 saatlik ağ kilidi (K6):** dört adreslik tek patlamadan sonra 24
  saat boyunca masum bir kullanıcının tek yazım hatası tanınmayan bütün
  adresleri 5 dk kilitliyor; uygulama her sabah yeniden başladığında
  "tanınan" küme boş. Belgeler ve uyarı/giriş iletileri bunu artık doğru
  anlatıyor. Önerilen "kilit başına her tanınmayan adrese tek doğrulama
  hakkı" iyileştirmesi **uygulanmadı**: adres değiştiren saldırgana kilit
  başına sınırsız tahmin verir (K6-c'yi boşaltır). Alternatifler (tanınan
  kümeyi diske yazmak, "liste" kipinde listedeki adresleri ağ kilidinden
  muaf tutmak) K6'yı değiştirir; proje sahibinin kararı.
- **Denetim izi saklama süresi:** boyut sınırlı döndürme "en az N gün"
  güvencesi vermez; istenirse tarih bazlı arşiv ya da günlük özet dosyası
  ayrı bir iş.
- **Faz 12 (anons):** yayın kapısı ve "KALDIR" kuralı serbest anons için de
  geçerli olmalı; anons metni denetim izine yazılmaz (alan izin listesi
  ve `tekrar` özeti buna göre tasarlandı).

**Faz 11 son denetim (29.11.2026) — kapatılan bulgular:**

- Windows uyarı penceresi notu: "İptal'e basın; dar kuralı Okul Zili kurar"
  güvencesi kaldırıldı. Not artık İptal'in de bir engelleme kuralı yazdığını
  ve SORUN-GIDERME 8'e göre silinmesi gerektiğini söylüyor; kural uygunken
  kart aynı ipucunu gösteriyor. Metin KULLANIM/SORUN-GIDERME ile testle
  eşleniyor.
- Denetim izi: dışa aktarım iki dosyanın tamamını aktarıyor (eski 10.000
  sınırı ret seliyle kimlikli kayıtları düşürüyordu); "son uzak eylem"
  yeniden açılışta yalnız ana dosyadan bulunuyor.
- Ağ profili kapısı: seçili adresin ağı Windows'ta "Ortak" ise ağ
  dinleyicisi açılmıyor (arayüz başına PowerShell profil sorgusu, arka
  planda, 120 sn önbellek); okunamazsa engel yok, kartta uyarı. SAHA-KABUL D
  adımına "Ortak'ta uyarı penceresi çıktı mı" eklendi. **Doğrulanmadı:**
  profil sorgusunun kısıtlı (AppLocker/ConstrainedLanguage) ortamlarda
  çalışması ve gerçek Ortak ağda pencerenin çıkmadığı (sahada).
- Uzak "sessize almayı kaldır": denetim + yazım tek kilit altında
  (`BellService._mute_lock`); araya giren yerel sessize alma silinmiyor.

### Faz 12 — Metinden sese anons (ayrı ayar, varsayılan kapalı)

- [ ] **12.1** Motor soyutlaması: Windows OneCore Türkçe sesi (varlığı
  kayıt defterinden yoklanır), Linux'ta kuruluysa `espeak-ng`; motor yoksa
  özellik panelde devre dışı ve nedeni yazılı. Uygulama ses modeli
  dağıtmaz ve indirmez.
- [ ] **12.2** Ortak metin normalleştirme (saf Python, testli): 300
  karakter sınırı, denetim karakteri/emoji/`<>&` temizliği, Türkçeye
  duyarlı büyük harf, en az bir harf şartı.
- [ ] **12.3** Sentez: ayrı işçi, tek elemanlı kuyruk, zaman aşımlı alt
  süreç, metin yalnız ortam değişkeni ya da standart girdiyle, gizli
  pencere, `SVSFIsNotXML`; çıktı 0,3–45 sn ve PCM16 değilse reddedilir.
- [ ] **12.4** Akış: yaz → kendi tarayıcında dinle → yayınla. Başa dikkat
  tonu, ayrı anons ses düzeyi, anons çıkışı tanımlıysa oraya; çalınınca
  dosya silinir, açılışta artıklar süpürülür.
- [ ] **12.5** Şablonları yalnız yerel yönetici tanımlar; panel kullanıcısı
  seçip yayınlar.

**Karar bekleyenler (proje sahibine ait):** zil bilgisayarının işletim
sistemi (Pardus'ta Tolga yok); panelde tek ortak parola mı, görev etiketli
ayrı hesaplar mı; durdur/sustur/ertele ilk sürümde sunulsun mu; telefon
erişimi; süreli açma (gün sonu / 30 gün / süresiz); kendinden imzalı TLS
(ileri sürüm). *Faz 9'un ayrı mı, panelle birlikte mi yayımlanacağı kararı
verildi: Faz 9–11 ve H1–H6 birlikte 0.9.2 olarak yayımlanır (proje sahibi,
06.12.2026).*

**Faz 11'de uygulanan varsayılan seçimler (proje sahibi onaylamadı;
değiştirilebilir, kod bu seçimlerle yazıldı):**

- **Tek ortak panel parolası** sürer; görev etiketli ayrı hesap yok, panel
  rolü sabit "nöbetçi". Sonucu: denetim izi kişiyi değil adresi gösterir.
- **TLS yok** (ertelendi): bağlantı şifresizdir; risk bilgilendirmesinin
  2. maddesinde ve belgelerde yazılıdır.
- **Telefon için ayrı tasarım yok** (ertelendi): okul içi adresteki bir
  telefon sayfayı açabilir ama sayfa telefona göre tasarlanmadı.
- **Süreli açma yok** (ertelendi): panel yönetici kapatana kadar açık
  kalır; kalıcı rozet ve risk maddesi 9 bunu hatırlatır.
- **Durdur / sustur / ertele panelde sunuluyor** (Faz 10'daki gibi);
  tören/ikaz yayını panelden durdurulamaz.
- **169.254.x.x (otomatik adres) hiçbir rolde kabul edilmez**; "özel ağ"
  yalnız 10/8, 172.16/12, 192.168/16'dır.
- **Okul saati payı 60 dakikadır** (ilk zilden önce / son zilden sonra);
  zil programı olmayan günde panelden zil çalınamaz.
- **Yayın kapısı zil bilgisayarının kendi tarayıcısındaki panel için de
  geçerlidir** (yalnız uygulama penceresi ve tepsi muaftır).
- **Kimliği bilinmeyen yayın korunan yayın sayılır** (panel `mesgul`
  yerine `kapi_korunan_yayin` alır).
- **Güvenlik duvarı kuralı kendiliğinden yazılmaz/güncellenmez**; her
  değişiklik yöneticiye sorulur ve Windows izin penceresi ister.

Sürüm numarası kararlaştırıldı: **0.9.2** (proje sahibi, 06.12.2026).
Karar hâlâ proje sahibinde: yukarıdaki ertelenenlerin hangi sürümde ele
alınacağı.

### Harici inceleme (06.12.2026) — H1–H6

Harici bir kod incelemesinin altı bulgusu kod üzerinden bağımsız doğrulandı
(her biri için ayrıca şüpheci ikinci görüş alındı); doğrulanan her sorun
önce kırmızı yanan bir `unittest` regresyon testiyle gösterildi, sonra
düzeltildi. Gömülü `src/pystray/` ve `vendor/` değişmedi. PR #17 ile main'e
birleştirildi; 0.9.2 sürümüyle yayımlandı.

- [x] **H1 Tepsi.** (a) GTK/AppIndicator arka uçlarında `run_detached` GLib
  döngüsü başlatmıyor, `@mainloop` işleri (simgeyi göster, menü, bildirim,
  durdur) Tk altında hiç işlenmiyordu → GLib varsayılan bağlamı
  `root.after` ile ana iş parçacığında pompalanır; `gi` yoksa tepsi yok
  sayılır. (b) Linux'ta tepsi "var" sanıldığı için çarpı yalnız küçültüyor,
  arayüzden çıkış yolu kalmıyordu → `tray.close_button_action`: yalnız
  Windows + hazır tepside gizle, aksi hâlde küçült/kapat sor. (c) Hazır
  olmadan ölen arka uçta daemon olmayan kurulum iş parçacığı sonsuza dek
  bekliyor, `available` yanlışlıkla True oluyordu → `okul_zili` içinde
  `pystray.Icon` alt sınıfı (hemen biten kurulum iş parçacığı, hazır olma
  Event'i, 5 sn zaman aşımı, geç hazır olan simge kendini kapatır).
  (d) `--tepsi-kontrol` `stop()` çağırmıyordu; kaynaktan Windows'ta süreç
  asılı kalıyordu (gözlendi) → `try/finally stop()`, hazır olmazsa 3.
  Win32 `_run` iş parçacığı bilerek daemon yapılmadı (çıkışta simge
  silinmezdi). Açık: Pardus VM'de simgenin gerçekten göründüğü ve menünün
  çalıştığı denenmeli (sahte modüllerle sınandı).
- [x] **H2 Güvenlik duvarı sonuç kaydı.** "kur" sonucu yalnız kuralın var
  olmasına bakılarak kaydediliyordu; eski kapıdaki (ya da devre dışı/Ortak
  profilli) kural yeni kapı için erken "kural yazıldı" kaydı düşürüyordu →
  sonuç yalnız istekten sonra başlatılan sorguda ve kural hedef kapıyla
  tam/kusursuz eşleşince düşer; 10 dk'da gelmeyen sonuç sessizce bırakılır.
  Ayrıca `test_remove_skips_elevation_when_the_rule_is_already_absent`
  testindeki her zaman 0 dönen sayım (`query_rule` → `query`) düzeltildi.
  "kaldır" dalı yanlış pozitif (hedef "yok"un kendisi).
- [x] **H3 Aynı güne iki planlı sınav.** Ders zillerini tümüyle susturan
  ikinci sınav birincinin anonslarını da siliyordu (`events = []`) →
  temel olaylar ile sınav anonsları ayrı tutulur, sonuç sıradan bağımsız.
  Kurallar arası pencere çakışması kaydetmede engellenir
  (`domain.exam_window_conflicts`); `SchoolConfig.validate`'e bilinçli
  konmadı. Eski ayar/yedekten gelebilecek çakışık çift için yayın kapısı
  (`services._ring_gate`) artık pencereleri kural başına eşler (diff
  incelemesinde bulundu: ikinci sınav sürerken kapı açılıyordu). Not: tören
  katmanı aynı saat/sıradaki sınav anonsunu da değiştirir — en üst katman
  olarak bilinçli bırakıldı, MIMARI'ye yazıldı.
- [x] **H4 Denetim izi / günlük etiketleri.** Saatlik tekrar özeti özgün
  `ayrinti`yı eziyordu; açık `ayrinti` verilen kayıtta `neden`/`dinleyici`
  düşüyordu; `adres_yok`, `kapi_kullanimda`, `hata` etiketsizdi (ekranda
  "kapı kullanımda — kapi kullanimda"); dışa aktarımda güvenlik duvarı
  eylemi/durumu ve kilit türü ham koddu → hepsi düzeltildi, panel
  modüllerinin her kodunun Türkçe etiketi olduğunu kaynak ağacından
  denetleyen kapsam testi eklendi. Adres yokken `remote_panel` artık
  `neden="soket"` değil `neden="adres_yok"` yazar; ekranda yanıltıcı
  "soket hatası" görünmez (PR incelemesi sonrası eklendi).
- [x] **H5a Olay günlüğü dışa aktarımı.** Ham `okul-zili.jsonl` maskesiz
  istemci adresleriyle kopyalanıyordu → dışa aktarılan dosyada adresler
  denetim iziyle aynı kuralla maskelenir. Yetki eklenmedi (nöbetçinin
  destek için günlük göndermesi korunur; ekran ve dosya zaten aynı
  kullanıcıya açık). "Pilot günlüğünü çözümle" dosya yazmıyor, adres
  okumuyor: değişmedi.
- [x] **H5b Yedekten durum dosyası ezme.** Yukarıdaki Faz 10 açık notu
  kapatıldı: yedek yalnız `sesler/<ad>.wav` taşır; ses dışı tek girdi
  yedeği bütünüyle reddeder; dışa aktarma da durum dosyasını gösteren ses
  yolunu atlar.
- [x] **H6 Kurulum doğrulama betikleri.** İki betik de `--panel-kontrol`
  koşar; Linux'ta her öz-test `timeout 20` ile sınırlı, zaman aşımı
  başarısızlık sayılır. Açık: betikler gerçek kurulumda (Windows paketli
  exe, Pardus `.deb`) bu oturumda koşulmadı.

---

## 5. Öncelik özeti

> Bu özet 0.6.2 değerlendirmesi sırasında yazıldı ve tarihsel kayıttır; Faz 0
> tamamlandı. Güncel durum her fazın kendi başlığındadır.

**Hemen (bu hafta):** Faz 0'ın tamamı — bugünkü kullanıcıyı etkileyen veri
kaybı ve sessiz arıza.

**Linux dağıtımından önce (zorunlu kapı):** Faz 1 — K1, Y2, O4 + CI.

**Sonraki sürümde:** Faz 2 + Faz 3.

**Fırsat buldukça:** Faz 4 + Faz 5.

En yüksek getirili tek hamle: **Faz 4/O1'deki tek doğruluk kaynağı** yeniden
düzenlemesi. Y1, O1 ve O2'nin ortak kök nedeni bu ikili veri modelidir; kalıcı
çözüm bu üç bulguyu birden kapatır.
