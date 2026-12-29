# Saha Kabul Formu

Bu belge kararlı sürüm kararı verilmeden önce her hedef sistemde doldurulur. Her test için tarih, uygulayan kişi/rol, işletim sistemi sürümü, ses kartı modeli, ses altyapısı ve sonuç kaydedilmelidir. Öğrenci veya öğretmen adı yazılmamalıdır.

## Sistem bilgileri

- Okul/test konumu:
- Tarih:
- Yerel profil: Yönetici / Nöbetçi / Salt görüntüleme
- İşletim sistemi ve sürüm:
- Bilgisayar modeli:
- USB ses kartı/sürücü:
- Amplifikatör ve hoparlör hattı:
- Ses altyapısı: Windows WinMM / PipeWire / PulseAudio / ALSA
- Paket SHA-256 doğrulandı: Evet / Hayır

## Temiz kurulum ve otomatik başlatma

1. Ağ bağlantısını kapatın ve dağıtıma uygun çevrimdışı paketi kurun.
2. İlk kurulum sihirbazını tamamlayın; her zil türünü ses testinde dinleyin.
3. Bilgisayarı yeniden başlatın ve uygulamanın kullanıcı oturumunda otomatik açıldığını doğrulayın.
4. Windows'ta yönetici PowerShell ile kurulum klasöründeki `Araclar\verify-windows-install.ps1` betiğini çalıştırın (kaynak depoda `tools\` altındadır).
5. Linux'ta grafik kullanıcı oturumunda `/usr/share/okul-zili/tools/verify-linux-install.sh` betiğini çalıştırın (kaynak depoda `tools/` altındadır).
6. Linux'ta PipeWire ve PulseAudio testleri ayrı temiz kurulumlarda tekrarlanmalıdır.

Sonuç/notlar:

## Ses güvenlik senaryoları

- Ders zili ve teneffüs zili tek tek duyuldu.
- Tören/anons sırası doğru ve sesler üst üste binmedi.
- Otomatik zil çalarken manuel zil isteği ikinci sesi başlatmadı.
- Ses dosyası kaldırıldığında yedek bip ve kritik görsel alarm oluştu.
- Bozuk WAV atandığında yedek bip ve kritik günlük kaydı oluştu.
- USB kartı çıkarıldığında varsayılan çıkışta bip denendi ve kalıcı alarm oluştu.
- USB kartı geri takılıp yeniden seçildiğinde normal ses geri geldi.
- İki ayrı kart kullanılıyorsa zil ve anons doğru cihazlara yönlendi.

Sonuç/notlar:

## Zaman ve güç senaryoları

- Bilgisayar uyutulup uyandırıldığında eski ziller topluca çalmadı.
- Duvar saati ileri ve geri değiştirilince kritik saat sıçraması kaydı oluştu.
- Gece yarısı geçişinde ertesi gün planı devreye girdi.
- UPS/elektrik kesintisi sonrası BIOS otomatik açılışı ve uygulama başlangıcı doğrulandı.
- Dizüstü bilgisayar bataryadayken Windows görevi çalışmaya devam etti.

Sonuç/notlar:

## Takvim ve yükseltme

- Tatilin ilk ve son gününde normal zil çalmadı.
- Tören, sınav, kısaltılmış gün, telafi günü ve ikili oturum örnekleri önizlendi.
- Bir önceki sürümün ayarlarıyla yükseltme yapıldı; program ve sesler korundu.
- Uygulama kaldırıldı; Görev Zamanlayıcı/systemd girdisinin sonucu denetlendi.
- Yeniden kurulumda paylaşım yedeği başarıyla geri alındı.

Sonuç/notlar:

## Yerel ağ paneli (yalnız panel kullanılacaksa)

Panel kullanılmayacaksa yalnız A adımı uygulanır. Bu bölümdeki ağ adımları geliştirme ortamında gerçek ağda **denenmemiştir** (otomatik testler yalnız 127.0.0.1 üzerinde, enjekte adreslerle koşar); gerçek ağ adresi, Windows izin penceresi (UAC) ve güvenlik duvarı kuralı ilk kez burada doğrulanır. Forma adres yazarken son bölümü gizleyin (ör. `192.168.1.x`); parola yazmayın.

Kapıyı dinleyen süreçleri görmek için (kapı 8765 ise; yalnız okuma yapan komutlardır):

```powershell
netstat -ano | findstr ":8765"
netsh advfirewall firewall show rule name="Okul Zili Yerel Ag Paneli"
```

```bash
ss -ltn | grep ":8765"
```

**A. Kapalıyken dinleyen kapı yok**

- Panel hiç açılmamış kurulumda (ve **Paneli kapat**tan sonra) yukarıdaki `netstat` / `ss` komutu 8765 için **hiç satır göstermedi**.
- Üst çubukta panel rozeti yok; **Sistem kontrolü → Yerel panel** "kapalı; uygulama hiçbir gelen bağlantıyı kabul etmiyor" diyor.
- Kural hiç kurulmamışken `netsh … show rule` kural bulamadı.

**B. Yalnız bu bilgisayar (varsayılan kapsam)**

- Panel parolası belirlenip **Paneli aç**a basıldı; rozet **Yerel panel AÇIK · kapı 8765**.
- `netstat` / `ss` yalnız `127.0.0.1:8765` satırını gösterdi (`0.0.0.0:8765` ya da ağ adresi **yok**).
- Zil bilgisayarının tarayıcısında `http://127.0.0.1:8765` açıldı; başka bir bilgisayardan `http://<zil bilgisayarının adresi>:8765` **açılmadı**.

**C. Ağa açma ve risk onayı**

- Kapsam **Yalnız listedeki adresler** seçildi, ağ adresi seçildi, listeye idari bilgisayarın adresi yazıldı; **Erişim ayarını kaydet**te dokuz maddelik pencere açıldı.
- Onay kutusu işaretlenmeden **Ağa aç** çalışmadı; **vazgeçildiğinde** kapsam değişmedi ve ağ dinleyicisi açılmadı.
- Onaydan sonra pencerede onay tarihi göründü; **Bilgilendirmeyi oku** metni yeniden gösterdi.
- **Windows:** kural kurulmadan önce rozet **Yerel panel AÇIK · kapı N** olarak kaldı, pencere "ağ paneli güvenlik duvarı kuralını bekliyor" dedi ve `netstat` yalnız `127.0.0.1:8765` satırını gösterdi (ağ adresinde henüz dinlenmiyor). Bu sırada Windows'un kendi **"Windows Güvenlik Duvarı bu uygulamanın bazı özelliklerini engelledi"** penceresi **çıkmadı**. (Çıktıysa not edin ve **İptal**e basın; D adımının son maddesini uygulayın.)
- Kural kurulduktan (D) sonra — Pardus/Linux'ta onaydan hemen sonra — rozet kırmızı **Ağ paneli AÇIK · adres:kapı** oldu.
- `netstat` / `ss` yalnız iki satır gösterdi: `127.0.0.1:8765` ve `<seçili adres>:8765`. **`0.0.0.0:8765` satırı yok.**
- Kapsam **Yerel ağdaki tüm cihazlar** seçildiğinde izin listesi kutusu kapandı ve "bu seçenekte izin listesi uygulanmaz" yazısı çıktı.
- Listeye `192.168.1.25/24` yazıldığında "hem tek adres hem alt ağ gibi yazılmış" hatası verildi (sessizce 256 adrese genişlemedi).
- Boş listeyle **Yalnız listedeki adresler** kaydedilemedi; listeye internet adresi (ör. `8.8.8.8`) ve `169.254.x.x` yazılınca satır numaralı hata verildi.

**D. Güvenlik duvarı (Windows)**

- Kural yokken idari bilgisayardan sayfa **açılmadı**; **Sistem kontrolü → Panel güvenlik duvarı** "güvenlik duvarı kuralı yok; kural kurulana kadar ağ paneli açılmaz" uyarısı verdi.
- **Kuralı kur** → Windows izin penceresi → **Evet**; kart birkaç saniyede "uygun" durumuna geçti ve **ağ paneli kendiliğinden açıldı** (rozet kırmızıya döndü). İzin penceresinde **Hayır** seçildiğinde "İşlem tamamlanmadı" yazdı, kural oluşmadı ve ağ paneli açılmadı.
- Kural kuruluyken ağ paneli açıldığında Windows'un kendi "… bazı özelliklerini engelledi" penceresi **çıkmadı**. (Bu, "önce kural, sonra dinleyici" sırasının dayandığı varsayımdır ve geliştirme ortamında denenememiştir; çıkıyorsa mutlaka not edin.)
- Windows Güvenlik Duvarı ekranında kural **devre dışı** bırakıldığında (sağ tık → Kuralı Devre Dışı Bırak) **Yeniden denetle**ye basıldığında (ya da kendiliğinden, en geç beş dakika içinde) kart "kural devre dışı bırakılmış" uyarısına geçti ve ağ paneli kapandı; **Kuralı güncelle**den sonra yeniden açıldı. (Türkçe Windows'ta `netsh` çıktısındaki "Etkin: Evet/Hayır", "Yön: Gelen", "Eylem: İzin Ver" sözcükleri ilk kez burada doğrulanır; kart "okunamadı" diyorsa `netsh advfirewall firewall show rule name="Okul Zili Yerel Ag Paneli"` çıktısını forma ekleyin.)
- `netsh … show rule` çıktısında: profiller yalnız Özel ve Etki alanı (Ortak **yok**), uzak adres yerel alt ağ, protokol TCP, yerel kapı panelin kapısı.
- Standart (yönetici olmayan) Windows hesabında izin penceresi yönetici parolası istedi ve kural yine yazıldı.
- Ağ profili **Ortak** yapıldığında idari bilgisayardan sayfa **açılmadı**; durum satırı ağın "Ortak" tanımlı olduğunu söyledi, `netstat` yalnız `127.0.0.1:<kapı>` satırını gösterdi ve Windows'un kendi "… bazı özelliklerini engelledi" penceresi **çıkmadı** (çıktıysa not edin, **İptal**e basın ve sonraki maddenin silme adımını uygulayın). **Özel**e dönünce ağ paneli birkaç dakika içinde (ya da Güvenlik duvarı kartındaki **Yeniden denetle** ile birkaç saniyede) kendiliğinden açıldı. Kart "ağ profili okunamadı" diyorsa forma not edin (profil sorgusu PowerShell ile yapılır; kısıtlı ortamlarda çalışmayabilir).
- Kapı numarası değiştirildiğinde ağ paneli kapandı ve pencere kuralı güncellemeyi önerdi; güncellemeden sonra ağ paneli yeni kapıda açıldı.
- **Windows Güvenlik Duvarı → Gelişmiş ayarlar → Gelen Kuralları**nda program adına (OkulZili) **Okul Zili Yerel Ag Paneli** dışında bir kural **yok**. Varsa (ör. Windows'un kendi uyarı penceresi daha önce yanıtlanmışsa) silindi ve **Kuralı güncelle**ye basıldı; engelleme kuralı duruyorken idari bilgisayardan sayfanın açılmadığı görüldüyse not edin.
- Pardus/Linux'ta: **Yönergeyi göster** bu bilgisayarın alt ağına ve kapısına uygun `ufw` komutunu gösterdi; uygulama güvenlik duvarında kendiliğinden değişiklik yapmadı.

**E. Erişim denemeleri**

- İzin listesindeki idari bilgisayardan giriş sayfası açıldı, parolayla girildi, öğrenci zili çalındı ve hoparlörden duyuldu.
- Zil bilgisayarında ilk uzak girişte uyarı ve tepsi bildirimi çıktı; panel şeridindeki **son uzak eylem** satırı doğru eylem/sonuç/adres/saati gösterdi ve dar pencerede (1366×768, pencere küçültülmüş) satırın sonu kesilmedi.
- **Liste dışı** bir bilgisayardan (aynı ağda) sayfa **açılmadı** (yanıtsız); olay günlüğünde "izin listesinde yok" kaydı o bilgisayarın adresiyle birlikte oluştu.
- **Öğrenci/misafir Wi-Fi'ına** bağlı bir cihazdan (telefon dâhil) sayfa **açılmadı**. Açıldıysa: kapsam **Yalnız listedeki adresler** olmalı ve ağ ayrımı ağ sorumlusuyla gözden geçirilmeli; bu madde geçmeden panel ağda bırakılmaz.
- Akıllı tahtadan sayfa **açılmadı** (ya da tahtalar izin listesinde değil).
- Okul dışından (mobil veriyle, okulun dış adresi üzerinden) sayfa **açılmadı**; modemde port yönlendirme **yok**.
- Kapsam **Yerel ağdaki tüm cihazlar** denendiyse: aynı ağdaki ikinci bir bilgisayar giriş sayfasını gördü, parolasız hiçbir işlem yapamadı.
- İdari bilgisayarda beş kez yanlış parola girildi: bekleme süresi gösterildi; aynı anda zil bilgisayarının kendi tarayıcısından doğru parolayla **girilebildi** (bir adresin hatası diğerini bekletmedi). Sekizinci hatada zil bilgisayarında kritik uyarı çıktı; **Giriş kilidini sıfırla** beklemeyi kaldırdı. Kritik uyarı metni kimin kilitlendiğini doğru söyledi ("tek bir cihazdan … başka cihazlardan giriş etkilenmez").

**F. Yayın kapısı**

- **Bugün zil çalma** zil bilgisayarından açıldığında panelde zil düğmeleri ve **Sessize almayı kaldır** düğmesi kapalıydı, nedeni yazılıydı; zil bilgisayarından kaldırılınca açıldı. Panelden **Bugünü sessize al** ile açılan sessize alma ise panelden **Sessize almayı kaldır** ile geri alınabildi.
- Okul saati dışında (son zilden 60 dakikadan fazla sonra) panelden zil çalınamadı; zil bilgisayarının penceresinden çalınabildi.
- Tören/İstiklâl Marşı çalarken panelden zil çalınamadı ve yayın panelden durdurulamadı.
- (Sınav planı varsa) sınav penceresinde panelden zil çalınamadı; "süre bitti" anonsu ertelendiğinde ertelenen saate kadar da çalınamadı.

**G. Adres kaybı ve kapatma**

- **Tek ağ bağlantılı bilgisayarda** ağ kablosu çekildiğinde (ya da Wi-Fi kapatıldığında) yaklaşık yarım dakika içinde "Ağ paneli açılamadı / adres bulunamadı" kritik uyarısı çıktı; `127.0.0.1` paneli ve ziller çalışmaya devam etti; `netstat`'ta `0.0.0.0` satırı **oluşmadı**. Kablo takılınca ağ paneli kendiliğinden geri geldi. (Uyarı çıkmadıysa ve rozet "Ağ paneli AÇIK" kaldıysa not edin: Windows'un kablo çekilince adresi tablodan düşürdüğü ya da "bağlantı kesik" işaretlediği varsayımı geliştirme ortamında denenememiştir.)
- Listeden idari bilgisayar çıkarıldığında o bilgisayardaki açık oturum kapandı.
- **Oturumları kapat** bütün oturumları düşürdü; panel açık kaldı.
- Şeritteki **Paneli kapat** paneli kapattı; uygulama kuralın durduğunu hatırlattı; **Kuralı kaldır**dan sonra `netsh … show rule` kural bulamadı; `netstat` 8765 için satır göstermedi.
- Uygulama kaldırıldığında (kural duruyorken) kaldırıcı kuralı sildi.
- Bilgisayar yeniden başlatıldı: panel önceki kapsamıyla açıldı, rozet doğru.

**H. Kayıt ve yedek**

- **Yönetim → Denetim izini dışa aktar** dosyasında giriş, eylem, ret, ayar değişikliği ve "risk bilgilendirmesi onaylandı" kayıtları vardı; olay/eylem/sonuç sütunları Türkçeydi ("Zil çal", "reddedildi: okul saati dışı"); adreslerin son bölümü gizliydi (`192.168.1.x`); parola yoktu.
- Veri dizininde iki denetim dosyası vardı: `denetim-izi.jsonl` (girişler, eylemler, ayarlar) ve `denetim-izi.jsonl.ret` (reddedilen bağlantılar, hatalı girişler).
- Paylaşım yedeği (`.okulzili`) alındı; içinde `uzak-erisim.json`, `denetim-izi.jsonl` ve `denetim-izi.jsonl.ret` **yok**.

Sonuç/notlar:

## Beş günlük pilot kapısı

Pilot boyunca uygulama günlüğünü ve dönen `.1`–`.5` dosyalarını saklayın. Beşinci öğretim günü sonunda uygulamada **Olay günlüğü → Pilot denetimi** düğmesini kullanın ve tüm günlük parçalarını seçin.

Kaynak depoyla çalışan teknik personel aynı işlemi komut satırından da çalıştırabilir (bu betik Windows kurulumunda bulunmaz; orada uygulamadaki düğmeyi kullanın):

```powershell
python tools\analyze_pilot_log.py gunlukler\okul-zili.jsonl* --en-az-gun 5
```

Linux (`.deb` kurulumunda betik `/usr/share/okul-zili/tools/` altındadır):

```bash
python3 /usr/share/okul-zili/tools/analyze_pilot_log.py gunlukler/okul-zili.jsonl* --en-az-gun 5
```

Çıkış kodu `0`, en az beş gün ve sıfır çift/sessiz başarısız olay göstermelidir. Yedek bip kullanımı sessiz hata değildir ancak nedeni bulunmadan kararlı sürüm onayı verilmemelidir.

- Pilot başlangıç/bitiş:
- Denetleyici sonucu:
- Çift olay sayısı:
- Başarısız/sessiz olay sayısı:
- Yedek bip sayısı ve açıklaması:
- Karar: Kabul / Düzeltme gerekli
