# Okul Zili

[Tanıtım ve indirme sayfası](https://okulapp.org/okul-zili/) · [Kullanım kılavuzu](https://okulapp.org/okul-zili/kilavuz/) · [GitHub sürümleri](https://github.com/aalidemirci/okulzili/releases)

<p align="center">
  <img src="assets/branding/okul-zili-256.png" width="128" height="128" alt="Okul Zili logosu">
</p>

Okul Zili; Windows ve Linux üzerinde çevrimdışı çalışan, Türkçe masaüstü arayüzlü bir ders zili uygulamasıdır. Haftalık programı, tatilleri ve telafi günlerini tek bir günlük olay listesine dönüştürür; çift çalmayı engeller ve normal ses dosyası kullanılamazsa gömülü olarak üretilen yedek bip sesini kullanır.

## Mevcut özellikler

- İlk ders, ders sayısı/süresi, teneffüs ve öğle arasından otomatik hesaplanan gün programları
- İsteğe bağlı öğrenci/öğretmen zili ve gün bazında değiştirilebilen öğrenci zili dakika farkı
- Bir günün programını seçili günlere veya tüm ders günlerine uygulama
- Ders yılı, iki dönem, ara tatiller, yarıyıl tatili ve dinî bayram tarihlerini yönetme
- Türkiye'nin sabit resmî tatillerini ve yarım gün arife kurallarını otomatik uygulama
- Değiştirilebilir WAV/MP3/FLAC/OGG sesleri ve merkez MEB duyurusu/üçüncü taraf dosya ayrımı
- Paketle gelen çevrimdışı öğrenci, öğretmen ve teneffüs kayıtlarından oluşan MEB Resmî Zil Sesleri grubu
- Hazır tören akışları, 10 Kasım senaryosu ve korumalı tatbikat sirenleri
- İlk açılışta yalnız okul adı ve zil ses çıkışını soran kurulum; zil düzeni Ders zilleri sayfasından tam gün veya ikili eğitim seçilerek kurulur
- Ders satırı tablosundan öğrenci, öğretmen ve bitiş saatlerini gün bazında düzeltme
- Tarih aralığı olarak tatil ve hafta sonuna telafi günü tanımlama
- Tören, sınav, kısaltılmış gün ve tarihe özel olay listeleri; aynı güne birden çok tören, tören diğer kuralların üzerine biner
- Sınav haftası planı: sınav saatlerinde ders zili yerine çanla başlayan hazırlık, başlangıç ve süre bitti anonsları; diğer ders zilleri isteğe bağlı sürer
- Sabah/öğleden sonra oturumları ve kayıtlı anons olayları
- Zil ve anonslar için aynı ya da ayrı ses çıkışı seçimi
- Her çalmadan önce cihaz ve WAV dosyası kontrolü
- Eksik ya da bozuk dosyada yedek bip ve kritik görsel uyarı
- Seçili USB cihazı kaybolduğunda erişilebilen varsayılan çıkıştan yedek bip denemesi
- Aynı anda iki sesin başlamasını engelleyen tek oynatma kuyruğu
- Uyku/uyanma ve kaçırılmış zil toleransı; uzun tören/ikaz yayını sırasında vadesi gelen zil yayın bitince çalar
- Kaçırılan, bekletilen ve sessize alınan ziller genel durum panelinde ve sistem tepsisinde uyarı olarak görünür
- Sistem kontrolü paneli (ses cihazı, dosyalar, takvim, otomatik başlatma) ve yerel JSON satır günlüğü
- Sonraki zil, kritik durum ve hızlı eylemleri gösteren sistem tepsisi
- PIN korumalı yönetici, nöbetçi ve salt görüntüleme profilleri; tek tıkla oturum kilitleme
- Karmayla doğrulanan, PIN ve günlük içermeyen paylaşılabilir yedekler
- Windows 10/11 ile Pardus 23 ve Ubuntu 22.04+ paketleme tanımları
- Oturum açılışında otomatik başlatma; görev eksik ya da bozuksa Sistem kontrolü uyarır ve tek tıkla onarır
- Haftalık yeni sürüm bildirimi (yalnız okulapp.org'dan sürüm numarası okunur, kapatılabilir)
- İsteğe bağlı yerel panel: tarayıcıdan zil çalma, sesi durdurma, günü sessize alma ve erteleme. Varsayılan kapalıdır; açıldığında yalnız aynı bilgisayardan erişilir. Yönetici isterse, risk bilgilendirmesini onaylayarak okulun yerel ağına (tek adres, isteğe bağlı adres izin listesi, ayrı panel parolası) açabilir; internet adreslerinden gelen bağlantı reddedilir (modemde port yönlendirme yapılmamalıdır), bağlantı şifresizdir
- Bulut, hesap, telemetri ve çevrimiçi etkinleştirme olmadan çalışma

## Ağ kullanımı

Uygulama çevrimdışı çalışır. Dışarıya yalnız üç durumda bağlanır: yöneticinin elle başlattığı MEB ses indirmesi (bu sürümde indirme adresi tanımlı ses yoktur, bu yol kullanılmaz), varsayılan kapalı saat karşılaştırması ve kapatılabilen haftalık sürüm numarası denetimi; hiçbiri okul, kişi ya da bilgisayar bilgisi göndermez. Bağlantı kabul ettiği tek yer isteğe bağlı yerel paneldir: varsayılan kapalıdır ve kapalıyken hiçbir kapı dinlenmez. Ayrıntılı beyan [MIMARI.md](MIMARI.md) "Ağ kullanımı" bölümünde, güvenlik açığı bildirme yolu ve tehdit modeli özeti [SECURITY.md](SECURITY.md) dosyasındadır.

## Sistem gereksinimleri

Kaynak koddan çalıştırmak için Python 3.10 veya üzeri ve Tk gerekir. Windows paketi Python çalışma zamanını içerir. Linux paketi `python3`, `python3-tk`, `python3-pil`, `python3-pil.imagetk`, `python3-six`, `python3-xlib`, `python3-gi`, `gir1.2-ayatanaappindicator3-0.1`, `tzdata`, `ffmpeg` ve kullanılabilir ses ortamına göre `pipewire-bin`, `pulseaudio-utils` veya `alsa-utils` ister.

## Geliştirici hızlı başlangıcı

```powershell
$env:PYTHONPATH = (Resolve-Path .\src)
python -m okul_zili
```

Testler üçüncü taraf test çatısı gerektirmez:

```powershell
$env:PYTHONPATH = (Resolve-Path .\src)
python -m unittest discover -s tests -v
```

Uygulama verileri Windows'ta `%LOCALAPPDATA%\OkulZili`, Linux'ta `$XDG_DATA_HOME/okul-zili` veya `~/.local/share/okul-zili` altında tutulur. Deneme ortamı için `OKUL_ZILI_DATA_DIR` değişkeni kullanılabilir.

Ayrıntılı kurulum için [KURULUM.md](KURULUM.md), günlük kullanım için [KULLANIM.md](KULLANIM.md), ses kayıtlarının kaynağı için [SES-KAYNAKLARI.md](SES-KAYNAKLARI.md), saha testi için [SAHA-KABUL.md](SAHA-KABUL.md), teknik tasarım için [MIMARI.md](MIMARI.md), sürüm durumu için [SURUM-NOTLARI.md](SURUM-NOTLARI.md) ve üçüncü taraf dökümü için [BAGIMLILIKLAR.md](BAGIMLILIKLAR.md) dosyasına bakın.

## Seslerin lisansı

İlk açılışta oluşturulan örnek zil ve AFAD ikaz sesleri uygulamanın matematiksel olarak ürettiği tonlardır. Teneffüs havuzundaki sözsüz parçalar kamu malı bestelerden yerel olarak sentezlenir; üçüncü taraf icra kaydı içermez. Ayrıntılı kaynak ve kullanım notları [SES-KAYNAKLARI.md](SES-KAYNAKLARI.md) dosyasındadır. Kullanıcı kendi müzik veya anons dosyalarının kullanım hakkından sorumludur.

Sistem tepsisi için LGPLv3 lisanslı `pystray` 0.19.5 kaynakları paketlenir. Pillow, six, CustomTkinter, darkdetect, packaging, miniaudio, cffi, tzdata ve Roboto yazı tipi lisans metinleri `THIRD_PARTY_LICENSES` dizinindedir ve her kurulum paketine kopyalanır.

## Lisans ve iletişim

Okul Zili, [PolyForm Noncommercial License 1.0.0](LICENSE) ile yayımlanır. Eğitim kurumları, kamu kurumları, kâr amacı gütmeyen kuruluşlar ve bireyler programı ticari olmayan amaçlarla kullanabilir. Bağlayıcı koşullar `LICENSE`, telif bildirimi `NOTICE` dosyasındadır.

Geliştirici: Ahmet Ali DEMİRCİ — aalidemirci@gmail.com
