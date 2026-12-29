# Kurulum Kılavuzu

Bu kılavuz teknik olmayan okul personeli için hazırlanmıştır. Kuruluma başlamadan önce bilgisayarın tarih ve saatinin doğru olduğundan, amplifikatörün açık olduğundan ve USB ses kartının takılı olduğundan emin olun.

## Windows 10 ve Windows 11

1. Size verilen `OkulZili-Kurulum-0.10.0.exe` dosyasını USB bellekten bilgisayara kopyalayın. Kurulumu, zil bilgisayarında **günlük kullanılan hesapta** oturum açmışken başlatın; UAC penceresine başka bir yönetici hesabının bilgileri girilse de otomatik başlatma görevi kurulumu başlatan hesaba yazılır.
2. Dosyaya çift tıklayın. Windows koruma uyarısı gösterirse dosyanın okul yönetiminin teslim ettiği kopya olduğunu ve yanında verilen `SHA256SUMS-<sürüm>.txt` (ör. `SHA256SUMS-0.10.0.txt`) dosyasındaki değerle eşleştiğini doğrulayın. Sonra **Ek bilgi → Yine de çalıştır** yolunu kullanın. Paket kod imzalı değildir; bu nedenle SmartScreen uyarısı beklenir.
3. Kurulum Türkçedir; **İleri** düğmelerini izleyin.
4. “Kullanıcı oturum açtığında Okul Zili'ni başlat” görevinin seçili olduğundan emin olun.
5. **Kur** düğmesine basın. Kurulum internet bağlantısı istemez.
6. Kurulum sonundaki **Okul Zili'ni çalıştır** seçeneğini işaretli bırakın.
7. İlk açılışta yönetici PIN'ini oluşturun ve bu PIN'i okulun güvenli kayıt yöntemine göre saklayın.
8. **İlk kurulum** ekranında yalnız okul adını ve zil ses çıkışını girin. Zil saatleri burada sorulmaz: uygulama başlangıç için 08:20'de başlayan 8 derslik hafta içi programıyla açılır ve sizi doğrudan **Ders zilleri** sayfasına alır. Okulunuzun düzenini oradan **tam gün** ya da **ikili eğitim** seçerek kurun; varsayılan saatleri tümüyle silmek için **Sıfırla ve yeniden oluştur** düğmesini kullanın (bkz. KULLANIM.md).
9. Otomatik açılan **Ses testi** ekranında her zil türünü ayrı ayrı deneyin. Amplifikatör seviyesini düşükten başlayarak ayarlayın.
10. Anons için ayrı bir ses kartı kullanılacaksa **Yönetim → Okul ve cihaz ayarları → Anons ses çıkışı** alanından seçin.
11. **Sistem kontrolü** sayfasında kırmızı “KRİTİK” satır kalmadığını ve **Otomatik başlatma** satırının “Uygun” olduğunu kontrol edin.

> Ekran görüntüsü yer tutucusu: Windows kurulum başlangıç ekranı

> Ekran görüntüsü yer tutucusu: SmartScreen “Ek bilgi” bağlantısı

> Ekran görüntüsü yer tutucusu: Sistem kontrolü ve ses testi

Kurulum, Görev Zamanlayıcı'da kurulumu başlatan kullanıcı oturum açtığında çalışan bir görev oluşturur. Pil/AC kısıtı kapalıdır; dizüstü bilgisayar bataryada olsa da uygulama başlar. Görev oluşturulamazsa kurucu uyarı gösterir; uygulamadaki **Sistem kontrolü → Otomatik başlatmayı onar** düğmesi görevi sonradan da yazabilir. 0.8.0 kurulu bilgisayarda bu görev hiç oluşmamış olabilir; 0.9.0 ya da sonraki bir sürümün üzerine kurulması sorunu giderir.

Uygulama internet varsa haftada en çok bir kez `okulapp.org`'dan yalnız en son sürüm numarasını okur ve yeni sürümü bildirir; okul ya da kişi bilgisi gönderilmez. Bu denetim **Yönetim → Okul ve cihaz ayarları** bölümünden kapatılabilir.

### Windows'ta kaldırma

**Ayarlar → Uygulamalar → Yüklü uygulamalar → Okul Zili → Kaldır** yolunu izleyin. Program dosyaları kaldırılır. Okul programı ve günlüklerin silinip silinmeyeceği saha politikasına göre ayrıca kontrol edilmelidir.

Kaldırıcı, yalnızca kendi kurulum dizinindeki çalışan `OkulZili.exe` sürecini kapatır ve “Okul Zili” Görev Zamanlayıcı görevini siler. Başka dizindeki aynı adlı bir program yol doğrulaması nedeniyle sonlandırılmaz. Yerel paneli okul ağına açtıysanız kaldırıcı **Okul Zili Yerel Ag Paneli** güvenlik duvarı kuralını da siler.

## Pardus 23 / Ubuntu 22.04 ve üzeri

1. Size verilen `okul-zili_0.10.0_all.deb` dosyasını bilgisayara kopyalayın.
2. Dosya yöneticisinden paket yükleyiciyle açın veya terminalde aşağıdaki komutu çalıştırın:

   ```bash
   sudo apt install ./okul-zili_0.10.0_all.deb
   ```

3. Uygulama menüsünde **Okul Zili** öğesini açın.
4. **Sistem kontrolü** sayfasına bakın ve **Sesler ve sirenler** sayfasından sesleri tek tek deneyin.
5. Oturum açılınca başlatma girdisi sistem genelinde kurulur. Kullanıcı hizmetini elle etkinleştirmek gerekirse:

   ```bash
   systemctl --user daemon-reload
   systemctl --user enable --now okul-zili.service
   ```

6. `loginctl enable-linger` kullanıcı hizmet yöneticisini oturum kapalıyken açık tutar:

   ```bash
   sudo loginctl enable-linger KULLANICI_ADI
   ```

Bu sürüm bir masaüstü uygulamasıdır. `enable-linger` tek başına grafik ekranı veya kullanıcı ses oturumunu oluşturmaz; bu nedenle oturum açılmadan zil çalacağı varsayılmamalıdır. Bu komut ancak kullanılan masaüstü ve ses oturumuyla saha testi yapılmışsa etkinleştirilmelidir. Oturumdan önce çalışma zorunluysa kısıtlı bir okul hesabında güvenli otomatik oturum açma seçeneği kurum politikasıyla değerlendirilmelidir.

Arayüz simgeleri ve sistem tepsisi için paket `python3-pil`, `python3-pil.imagetk`, `python3-six`, `python3-xlib`, `python3-gi` ve Ayatana AppIndicator çalışma zamanını; saat dilimi verisi için `tzdata`, ses dönüştürme için `ffmpeg` paketini ister. Pardus 23'te bunlar sistem paketlerinden kurulur; Ubuntu 22.04 çevrimdışı kurulum belleğinde bu bağımlılıkların `.deb` dosyaları da bulunmalıdır. Arayüz kütüphaneleri (`customtkinter`, `darkdetect`, `packaging`) Pardus depolarında bulunmadığından `.deb` paketinin içinde `/usr/lib/okul-zili/vendor` altına gömülü gelir; sistemin kendi Python paketleriyle çakışmaz, ayrıca kurulum gerekmez. Linux'ta çarpı düğmesi “Pencere küçültülsün mü?” diye sorar: **Evet** pencereyi görev çubuğuna küçültür (tepsi simgesi görünmese bile uygulama görev çubuğundan geri açılabilir), **Hayır** onayınızla uygulamayı kapatır. Tepsi arka ucu açılamazsa uygulama görev çubuğunda çalışmayı sürdürür ve olay günlüğüne uyarı yazar.

> Ekran görüntüsü yer tutucusu: Pardus paket yükleyici

> Ekran görüntüsü yer tutucusu: Uygulama menüsü

> Ekran görüntüsü yer tutucusu: PipeWire/PulseAudio ses seçimi

### İnternetsiz kurulum

Windows kurucusu uygulama çalışma zamanını içinde taşır. Linux `.deb` paketi sistem Python ve Tk paketlerini kullanır. İnternetsiz Linux kurulumu yapılacaksa işletim sistemi kurulum medyasında veya USB bellekte belirtilen sistem paketlerinin de bulunması gerekir. Uygulama çalışmak için internet bağlantısına ihtiyaç duymaz. İnternet varsa haftada en çok bir kez `okulapp.org`'dan yalnız en son sürüm numarasını okur (kapatılabilir); saat karşılaştırması yalnız yönetici açarsa çalışır. Bu sürümde internetten indirilen ses yoktur; bütün sesler paketle gelir. Ayrıntı: MIMARI.md “Ağ kullanımı”.

Dağıtıma özgü eksiksiz bağımlılık belleği, internete bağlı ve hedefle aynı sürümdeki temiz bir Pardus/Ubuntu makinesinde hazırlanmalıdır:

```bash
sudo ./tools/prepare-linux-offline-bundle.sh \
  ./dist/okul-zili_0.10.0_all.deb \
  ./dist/vendor-linux
```

Üretilen dizindeki tüm `.deb` dosyaları ve `SHA256SUMS.txt` USB belleğe birlikte kopyalanır. Araç kurulu paketleri yeniden indirmek için `--reinstall` kullanır; yine de ağsız kabul testi mutlaka ayrı temiz makinede yapılmalıdır.

Windows için yalnız kurulum programı (`OkulZili-Kurulum-0.10.0.exe`) ve taşınabilir zip dağıtılır; ikisi de Python çalışma zamanını, arayüz kütüphanelerini ve saat dilimi verisini içinde taşır, ek kurulum gerektirmez. Kaynak koddan çalıştırmak isteyen teknik personel için gereken paketler `pyproject.toml` içinde listelenir.

### Güncelleme

Yeni sürümü eskisinin üzerine kurmadan önce ayarlar dosyasını yedekleyin. Windows kurucusu, çalışan Okul Zili'ni (sistem tepsisinde olsa da) dosyaları kopyalamadan önce kendisi kapatır; kurulum bitince uygulamayı yeniden başlatın. Uygulama güncel ayar şemasını ve bir önceki şemayı (v6; açılışta kendiliğinden çevrilir) destekler. Daha eski ya da okunamayan ayar dosyası silinmez, `ayarlar.json.bozuk-<tarih>` adıyla kenara alınır; önce son sağlam yedek (`ayarlar.json.bak`) denenir, o da okunamazsa uygulama varsayılanlarla açılır. Durum kritik uyarı panelinde bildirilir. İnternetten otomatik güncelleme yapılmaz.
