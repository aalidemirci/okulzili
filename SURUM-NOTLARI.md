# Sürüm Notları

## 0.10.0 — Yeni arayüz ve genel denetim

Arayüz baştan düzenlendi; zil motoru, ses, yedek ve yerel panel denetlenip bulunan hatalar giderildi. Ayar dosyalarının biçimi değişmedi: 0.9.3'ten yükseltmede ayarlar, programlar ve günlükler korunur.

### Yükseltirken

- **Elle yazılmış saatleri kontrol edin.** Daha önce bir saati noktayla ("08.20") yazdıysanız 08:00 olarak kaydedilmiş olabilir. Yükseltme kayıtlı zilleri değiştirmez. **Ders zilleri** sayfasında formdaki ilk ders saatini tablodaki zillerle karşılaştırın; farklıysa **Oturumu hesapla ve kaydet** düğmesine basın. Eklediğiniz tören ve anonslarla **Tatil ve törenler** sayfasındaki saatlere de bakın.
- **Bayram tarihlerini girin.** Ramazan ya da Kurban Bayramı tarihi eksikse **Sistem kontrolü** artık uyarır.
- **Linux'ta yeni bağımlılık:** paket `python3-pil.imagetk` ister. İnternete bağlı bilgisayarda `apt` kendisi kurar; internetsiz bilgisayar için çevrimdışı kurulum belleğini bu sürümle yeniden hazırlayın (KURULUM.md, "İnternetsiz kurulum").

### Arayüz

- **Genel durum:** o an hangi derste ya da teneffüste olunduğu ve bitmesine kaç dakika kaldığı, bugünün akışını gösteren zaman şeridi ve bugünün bütün zilleri (çaldı, çalmadı, sıradaki, ertelendi) tek sayfadadır. Uygulama açılmadan önceki bir zil "Çaldı" diye değil "Geçti" diye gösterilir.
- **Ders zilleri:** haftanın günleri üstte sekmedir; ders akışı formu ile sonuç tablosu yan yanadır. Kaydedilmemiş değişiklik "Önizleme · kaydedilmedi" diye işaretlenir.
- **Akademik takvim:** bütün ders yılı renkli bir yıl takvimidir; bir güne tıklayınca o gün ne çalacağı yazar.
- **Tatil ve törenler** listesinde her kaydın bugüne göre konumu (Geçti, Sürüyor, 7 gün sonra) görünür.
- **Pencereler** aynı görünüme geçti: Enter kaydeder, Esc kapatır, imleç ilk alanda açılır, düğmeler küçük ekranda da görünür kalır. Kayıt başarısız olursa pencere kapanmaz, yazdıklarınız kaybolmaz.
- **Dar pencere:** 900×640'ta da düğme yazıları kesilmez; saat, rozetler ve ikinci derecedeki alanlar yer açar.
- **Klavye:** Ctrl+1 … Ctrl+8 sayfalar arasında geçer.
- **Yerel panel sayfası** yenilendi: durum kartı, her zaman erişilen "Sesi durdur", yalnız o an işe yarayan "Bugünü sessize al" ya da "Sessize almayı kaldır" düğmesi. Oturum süresi dolunca neden giriş istendiği yazar.

### Düzeltilen hatalar

- **Linux'ta program çökebiliyordu:** arayüz kitaplığı her açılışta yazı tipi dosyalarının üzerine yazıyordu. Okul Zili tepside çalışırken simgesine yeniden tıklamak, çalışan programı "Bus error" ile kapatabiliyordu. Dosyalar artık yalnız değişmişse ve tek adımda yenilenir.
- **Saat yazımı:** "08.20" yazınca 08:00 sayılıyor, zil 20 dakika erken çalıyordu. "8:20", "08:20" ve "08.20" artık aynı saattir; anlaşılmayan yazım reddedilir.
- **Saat geri alınınca zil kaybı:** bilgisayarın saati yanlışlıkla ileri gidip düzelince, o arada "tamamlandı" sayılan ziller o gün çalmıyordu; artık yeniden sıraya girer.
- **Ders saatini elle düzeltme:** bir dersin öğrenci zili ya da bitişi silinmişse tablo sonraki dersin zilini gösteriyor, düzeltme yanlış dersi değiştiriyordu.
- **Hafta içi sıfırlama** cumartesi ve pazar programını da siliyordu.
- **Linux ses çıkışı:** ses sunucusuna bağlanamayan oynatıcı yerine sıradaki denenir; ses kartı yokken açılan sahte çıkış (`auto_null`) artık "çalışıyor" sayılmaz.
- **Silinen ayar dosyası:** `ayarlar.json` yoksa ama yedeği duruyorsa okulun programı yedekten geri gelir; eskiden boş kurulum açılırdı.
- **PIN:** diske yazılamayan yeni PIN o oturumda geçerli görünüyor, yeniden başlatınca çalışmıyordu; artık eski PIN geçerli kalır ve hata gösterilir.
- **Yedek:** geri yüklenemeyecek kadar büyük yedek baştan oluşturulmaz; bozuk yedek anlaşılır hata verir.
- **Bozuk ses dosyası** sistem denetimini düşürebiliyordu; artık yalnız o dosya "bozuk" görünür.
- **Teneffüs müziği:** eski tarihli bir dosyayla değiştirilen parçanın yerine önceki müzik çalıyordu; panel ayrıca müziği "çalan ses" olarak göstermiyordu.
- **Panel güvenliği:** giriş doğrulanırken parola değişirse o adres "tanınan" sayılmaz. Panelden reddedilen istek üç saniye beklemeden yinelenebilir.
- **Denetim izi:** disk doluyken yazılamayan yineleme özeti kaybolmaz.
- **Sistem kontrolü** Ramazan ya da Kurban Bayramı tarihi girilmemişse uyarır: girilmezse bayramda ders zilleri çalar.
- **Linux paketi** `python3-pil.imagetk` bağımlılığını da ister (eksikse pencere açılmıyordu); `build-deb.sh` otomatik başlatma dosyasını doğru adla kurar.

> **Saha notu:** yeni görünüm Linux'ta sanal ekranla (açık ve koyu tema; %100, %125 ve %150 ölçek) denetlendi. Windows 11'de (%150 ölçek) sayfalar gözle denetlendi; paketli program zamanı gelen zili gerçek ses kartından çaldı. Gerçek Pardus masaüstünde ve okulun ses düzeninde henüz denenmedi.

## 0.9.3 — Kalıcı durum şeridi ve arayüz iyileştirmesi

Bu sürüm yalnız masaüstü arayüzünü ve yerel panelin görünümünü değiştirir; zil zamanlaması, ayar dosyaları ve panelin güvenlik kuralları 0.9.2 ile aynıdır. 0.9.2'den yükseltmede ayarlar, programlar ve günlükler korunur.

- **Kalıcı durum şeridi:** ziller duraklatıldığında, "Bugün zil çalma" açıkken ya da bir yayın veya teneffüs müziği sürerken her sayfanın üstünde bir şerit ve üst çubukta bir rozet görünür; **Zilleri sürdür**, **Sessize almayı kaldır** ve **Durdur** tek tıkla oradan yapılır. Amaç, duraklatmanın ya da sessize almanın unutulup okulun zilsiz kalmasını önlemektir.
- **Genel durum:** sonraki zil kartı canlı geri sayım gösterir; duraklatılmışken ya da sessizdeyken kart bunu açıkça yazar. Sessize alma gün sonunda bittiği için ertesi günün zili "sessize alındı" diye gösterilmez.
- **Olay günlüğü:** arama kutusu ve Tümü/Uyarılar/Kritik/Panel süzgeci. "Panel" panel kayıtlarını (panel ayarları zil bilgisayarından değiştirilse de) ve panelden yapılan işlemleri gösterir; zil bilgisayarının kendi penceresinden yapılan zil, durdurma ve duraklatma işlemlerini göstermez.
- **Görünüm:** yan menü simgeleri, tablolarda zebra satırlar, yeni ve güncellenen öğelerde platforma göre ortak yazı tipi yardımcıları (Windows'ta Segoe UI Variable, Linux'ta Noto Sans/DejaVu Sans Mono); üst çubuğun bir kısmı ve iletişim pencereleri henüz bu yardımcılara geçirilmedi. Sonraki zil ve duraklatılmış durumda tepsi ipucu, sıradaki zil başka bir gündeyse gün ve tarihi de yazar. Yerel panelin renkleri masaüstü paletine yaklaştırıldı; açık ve koyu temada tüm metin/zemin çiftleri WCAG AA kontrastını (4,5:1) geçer.
- **Güvenlik payı:** arayüz metinlerinde renkli emoji kullanılmaz; Ubuntu 22.04'teki libXft 2.3.4 renkli emoji yazı tipine düşen karakteri çizerken uygulamayı kapatabilir. `test_packaging` bunu denetler.
- `--arayuz-kontrol` öz-testi şeridin duraklatınca görünüp sürdürünce gizlendiğini ve zebra etiketlerini de denetler (kod 50–52).

> **Saha notu:** yeni görünüm Ubuntu 22.04 ve Pardus masaüstünde henüz gözle denetlenmedi.

## 0.9.2 — Yerel web paneli, okul ağına açma ve sağlamlaştırma

Bu sürüm 0.9.1'den sonraki dört çalışmayı birlikte taşır: zil bilgisayarından açılan yerel panel (Faz 10), panelin isteğe bağlı olarak okul ağına açılması (Faz 11), üçüncü denetimin düzeltmeleri (Faz 9) ve harici incelemenin düzeltmeleri (H1–H6). Panel varsayılan olarak kapalıdır; 0.9.1'den yükseltmede kapalı kalır. Kurucu güvenlik duvarı kuralı eklemez, kaldırıcı uygulamanın yazdığı kuralı siler.

> **Saha uyarısı:** okul ağına açma gerçek okul ağında, gerçek Windows izin penceresi ve güvenlik duvarı kuralıyla; Linux tepsi simgesi gerçek Pardus masaüstünde henüz denenmedi (SAHA-KABUL.md). Bu iki özelliği okulda kullanmadan önce SAHA-KABUL.md'deki adımları uygulayın.

### Yerel panel (Faz 10)

Yerel ağa açma aşağıdaki Faz 11 bölümündedir; metinden sese anons (Faz 12) yoktur.

- **Yerel panel (varsayılan kapalı):** zil bilgisayarının kendi tarayıcısından (`http://127.0.0.1:8765`) zil çalma, kayıtlı anons, sesi durdurma, "Bugün zil çalma" ve sonraki zili 5 dk erteleme. **Varsayılan olarak yalnız zil bilgisayarının kendisinden açılır**; okul ağına açma ayrı bir ayardır (aşağıda, Faz 11). Yönetici **Yönetim → Yerel panel** bölümünden açar; kapalıyken uygulama hiçbir bağlantı kabul etmez. Panel açıkken üst çubukta **Yerel panel AÇIK** rozeti ve Sistem kontrolü'nde "Yerel panel" satırı görünür.
- **Ayrı panel parolası:** panel yerel PIN'i kabul etmez; en az 10 karakterlik, yalnız rakam olmayan, kolay tahmin edilmeyen (okul adı, yaygın sözcük ve `p@ssw0rd` gibi yazımı, klavye/sayı dizisi içermeyen) ayrı bir parola ister ("Öner" düğmesiyle üretilebilir). Hatalı denemelerde bekleme süresi 5 dakikaya kadar uzar; art arda sekizinci hatada ve 24 saatte yirminci hatada pencerede kritik uyarı çıkar (yirminciden sonra her hatalı deneme o adresin girişlerini 5 dakika kilitler), yönetici beklemeyi "Giriş kilidini sıfırla" ile kaldırabilir. Parola değiştirilirken doğrulanmakta olan giriş oturum alamaz. Yerel PIN girişinin sayacı bundan etkilenmez.
- **Tören ve tatbikat sesleri korunur:** İstiklâl Marşı, saygı duruşu, sınav anonsları, tatbikat ve AFAD ikaz sesleri panelden çalınamaz; tören/ikaz yayını panelden durdurulamaz; "Zilleri duraklat" panelde yoktur.
- **Elle çalmada kayıt:** pencereden, tepsiden ya da panelden yapılan her çalma, durdurma, susturma, duraklatma ve erteleme artık olay günlüğüne kimin (profil/panel) yaptığıyla birlikte yazılır; olay günlüğü sayfası bu kayıtları ve panel giriş/çıkışlarını Türkçe ve ayrıntılı gösterir (kim, hangi adresten, ne, hangi sonuçla).
- **Yedek:** panel ayarı ve parolası `.okulzili` yedeğine girmez; panel ayarı içeren hazırlanmış bir yedek geri yüklenmez.
- **Ağ kullanımı beyanı:** MIMARI.md'de giden (MEB ses indirme, SNTP, sürüm denetimi) ve gelen (yerel panel) bağlantılar tek "Ağ kullanımı" bölümünde tanımlandı.
- **Paketleme:** yeni `--panel-kontrol` öz-testi Windows derleme zincirinde paketli exe üzerinde koşar.

### Okul ağına açma (Faz 11)

Bu bölümdeki ağ davranışı otomatik testlerle yalnız bu bilgisayar üzerinde (127.0.0.1, enjekte adreslerle) sınandı; gerçek okul ağında, gerçek Windows izin penceresiyle ve gerçek güvenlik duvarı kuralıyla **henüz denenmedi** (SAHA-KABUL.md "Yerel ağ paneli"). Paketli Windows exe'nin öz-testleri (`--panel-kontrol` dahil) geçti.

- **Panel isteğe bağlı olarak okul ağına açılabilir.** **Yönetim → Yerel panel**de üç erişim kapsamı vardır: **Yalnız bu bilgisayar** (varsayılan, öncekiyle aynı) · **Yalnız listedeki adresler** · **Yerel ağdaki tüm cihazlar**. Adres sınırlaması isteğe bağlıdır ve parolanın yerine geçmez. İzin listesine tek adres (`192.168.1.25`) ya da alt ağ (`192.168.1.0/24`) yazılır; en çok 64 satır. Liste yalnız **Yalnız listedeki adresler** seçiliyken uygulanır; **Yerel ağdaki tüm cihazlar**da liste kutusu kapalıdır ve bunu yazar. `192.168.1.25/24` gibi tek adres + alt ağ karışımı sessizce 256 adrese genişletilmez, düzeltilmesi istenir.
- **Yalnız okul içi adresler.** Okul içi adresler (10.x.x.x, 172.16–31.x.x, 192.168.x.x) dışından gelen bağlantı her kapsamda reddedilir; bunu kapatan ayar yoktur. (Yine de modemde port yönlendirme yapmayın: yönlendiren bazı cihazlar bağlantıyı okul içinden geliyormuş gibi gösterir.) Panel bütün ağ arayüzlerinde değil, yalnız yöneticinin seçtiği tek adreste dinler. Seçili adres kaybolursa (kablo çekildi, Wi-Fi koptu, adres değişti) ağ paneli kapanır, zil bilgisayarındaki panel sürer, kritik uyarı çıkar ve adres geri gelince kendiliğinden yeniden açılır.
- **Risk bilgilendirmesi.** Panel ağa açılırken dokuz maddelik metin gösterilir ve açık onay istenir; onayın tarihi kaydedilir. Metin bir güncellemeyle değişirse panel kendiliğinden yalnız bu bilgisayara döner ve yeniden onay ister. Aynı metin KULLANIM.md'dedir. **Bağlantı şifresizdir (TLS yok)**; panel parolasını başka hiçbir yerde kullanmayın.
- **Güvenlik duvarı (Windows).** Gereken tek kuralı uygulama, yöneticinin onayıyla (Windows izin penceresi) yazar ve siler: yalnız Özel/Etki alanı ağ profili, yalnız yerel alt ağ, yalnız panelin kapısı. Kaldırıcı kuralı siler. **Ağ paneli kural kurulmadan açılmaz** (önce kural, sonra dinleme): böylece Windows'un kendi "bu uygulamanın bazı özelliklerini engelledi" penceresi çıkmaz ve o pencerenin yazacağı geniş izin ya da engelleme kuralları oluşmaz. Windows ekranından devre dışı bırakılmış ya da "engelle"ye çevrilmiş kural "uygun" sayılmaz. **Sistem kontrolü**nde "Panel güvenlik duvarı" satırı "ağ için ayarlı ama kural yok" ve "kural var ama ağa kapalı" durumlarını gösterir. Kapı değişince kural kendiliğinden güncellenmez (Windows yönetici izni ister): ağ paneli kapanır, pencere güncellemeyi önerir ve güncellenince yeni kapıda açılır. Pardus/Linux'ta güvenlik duvarına dokunulmaz; yalnız yapılacak işlemi anlatan yönerge gösterilir.
- **Giriş sınırı ağa göre yeniden tasarlandı.** Bekleme adrese göredir: bir bilgisayardaki hatalı denemeler başka bilgisayardaki kullanıcıyı bekletmez. Çok sayıda adresten gelen denemeler yalnız panele daha önce doğru parolayla girmemiş ağ adreslerini kilitler; zil bilgisayarının kendisi etkilenmez. Kritik uyarılar kimin kilitlendiğini yazar (tek cihaz mı, panele daha önce girmemiş ağ cihazları mı). Bilinen sınır: dört ayrı adresten 20 hatalı deneme biriktikten sonraki 24 saat boyunca tek bir hatalı deneme (yazım hatası da olsa) bu tür cihazları 5 dakika kilitler; çıkış yolu **Giriş kilidini sıfırla**dır. Bir adresten aynı anda en çok dört bağlantı kabul edilir.
- **Zil bilgisayarında görünürlük.** Ağa açıkken üst çubukta kırmızı **Ağ paneli AÇIK · adres:kapı** rozeti; sayfaların üstünde panel adresi (kopyalanabilir), altında son uzak eylem satırı (sonuç başta; dar pencerede kesilmez), **Oturumları kapat** ve tek tıkla **Paneli kapat**. Başka bir bilgisayardan ilk girişte uyarı ve tepsi bildirimi çıkar (aynı anda giren her bilgisayar için ayrı).
- **Panelden zil çalma kısıtları (yayın kapısı).** "Bugün zil çalma" açıkken, planlı sınav sürerken, tören/tatbikat/planlı anons çalarken ve okul saati dışında (günün ilk zilinden 60 dakika önce … son zilinden 60 dakika sonra) panelden zil çalınamaz; sayfa düğmeleri kapalı gösterir ve nedenini yazar. Durum görüntüleme ve "Sesi durdur" açık kalır. Zil bilgisayarından açılan "Bugün zil çalma" panelden **kaldırılamaz** (panel yalnız kendi açtığını kaldırabilir); "süre bitti" anonsu ertelenen sınav, anons çalana kadar sürüyor sayılır. Zil bilgisayarının kendi penceresi etkilenmez. Bu kısıt zil bilgisayarının kendi tarayıcısındaki panel için de geçerlidir (Faz 10 davranışından fark).
- **Denetim izi.** Panel girişleri, eylemleri, retler, ayar değişiklikleri ve risk onayı olay günlüğüne ek olarak ayrıca tutulur; parola yazılmaz. İki dosya vardır: `denetim-izi.jsonl` (başarılı girişler, eylemler, ayarlar, onay) ve `denetim-izi.jsonl.ret` (reddedilen bağlantılar — hangi adresten geldiğiyle — ve hatalı girişler); ağdaki bir cihazın ret seli giriş/eylem kayıtlarını dosyadan düşüremez. Aynı kayıt saatte en çok 12 kez yazılır, fazlası tek satırda özetlenir. **Yönetim → Denetim izini dışa aktar** kayıtları Türkçe adlarla ve adresleri maskeleyerek (ör. `192.168.1.x`) CSV ya da metin dosyası üretir. Denetim izi yedeğe girmez, geri yüklemeyle değişmez.
- **Geriye uyum.** Önceki panel ayarı (`uzak-erisim.json`) aynen okunur ve "yalnız bu bilgisayar" kapsamında kalır.
- **Yeni komut satırı bayrakları:** `--guvenlik-duvari-kur <kapı>` ve `--guvenlik-duvari-kaldir` (arayüz bunları yönetici izniyle kendisi çalıştırır). `--panel-kontrol` öz-testi ağ kipinin kabul kararını da sınar.
- **Bu çalışmada olmayanlar (bilinçli):** TLS, kişiye özel panel hesabı (tek ortak parola sürer), telefon için ayrı tasarım, süreli (kendiliğinden kapanan) açma, metinden sese anons.
- **Bilinen eksikler:** "Zilleri duraklat" durumu yayın kapısına dâhil değildir; denetim izi boyutla sınırlıdır (belirli bir gün sayısı garanti edilmez); Windows'un kendi uyarı penceresinin program adına yazdığı kurallar uygulama tarafından algılanmaz (SORUN-GIDERME.md'de elle silme yolu); "kural varken Windows uyarı penceresi çıkmaz" ve "kablo çekilince adres tablodan düşer" varsayımları gerçek bilgisayarda henüz doğrulanmadı.

### Zemin sağlamlaştırma (Faz 9)

27.11.2026 üçüncü denetiminin (DEGERLENDIRME-VE-PLAN.md, U1–U14) düzeltmeleri. Yerel ağ panelinden bağımsızdır.

- **Erteleme sınırı:** bir zil en çok üç kez ve toplamda en çok 30 dakika ertelenebilir, kendi gününün dışına ertelenemez; sınır aşılınca gerekçesi gösterilir. Önceden art arda ertelemeyle zil ertesi güne kayabiliyor ya da sessizce kaybolabiliyordu.
- **Uzun yayın sonrası ziller:** elle yayın ya da anons sürerken bekleyen ziller yayın bitince topluca çalmaz; yalnız en son zil (bekleyenler arasında tören varsa tören) çalar. On dakikadan uzun bekleyen zil geç çalınmaz, uyarıyla kaydedilir. Yayın zil saatinden bir saniye önce başlasa da zil artık "kaçırıldı" sayılmaz.
- **Ses dosyaları:** 24 bit gibi 16 bit olmayan WAV dosyaları içe aktarılırken 16 bite çevrilir; ses düzeyi %100 değilken bu tür dosyalar artık yedek bip yerine kendi sesiyle çalar. İçe aktarmada süre sınırı 15 dakikadır (teneffüs müziğinde 60 dakika); veri dizininde duran daha uzun kayıtlar çalmaya devam eder.
- **Sesi durdurma:** çalma başlarken gelen durdurma isteği kaybolmaz; bayat bir durdurma sonradan başlayan zili kesmez.
- **"Bugün zil çalma" ve "Zilleri duraklat":** pencere ile tepsiden aynı anda verilen aynı yöndeki iki istek birbirini geri almaz.
- **Giriş sınırı:** hatalı PIN beklemesi eşzamanlı denemelerde de uygulanır; başka bir pencerenin sayacı silinmez; sistem saati geri alınınca bekleme uzamaz.
- **Ayar kaydı:** eşzamanlı kayıtlar sıraya girer; Windows'ta dosya kilitliyken çıkan hata artık anlaşılır bir kayıt hatası olarak gösterilir.
- **Açılış:** giriş penceresi beklenirken arka plan işlerinin arayüze bıraktığı işler kaybolmaz. Teneffüs müziği başlatılamazsa artık uyarı verilir. Yinelenen aynı uyarı panelde tek satırda sayaçla toplanır.
- **Çevrimdışı denetimi:** test artık alt paketleri ve sunucu modüllerini de tarar; `.deb` üreticisi alt paketleri pakete alır.

### Harici inceleme düzeltmeleri (H1–H6)

Harici bir kod incelemesinin altı bulgusu (DEGERLENDIRME-VE-PLAN.md, H1–H6) doğrulandı ve düzeltildi. Linux tepsisi ve kurulum doğrulama betikleri bu makinede (Windows) yalnız sahte modüllerle ve sözdizimi denetimiyle sınandı; Pardus'ta gerçek tepsi simgesi henüz denenmedi.

- **Sistem tepsisi:** tepsi simgesi artık yalnız gerçekten hazır olduğunda "çalışıyor" sayılır; hazır olamayan simge süreci asılı bırakmaz. Pardus/Linux'ta (AppIndicator) simge, menü ve bildirimler için gereken döngü artık işletiliyor.
- **Pencereyi kapatma (Linux):** çarpı düğmesi artık "Pencere küçültülsün mü?" diye sorar: **Evet** görev çubuğuna küçültür, **Hayır** onayla uygulamayı kapatır. Önceden tepsi simgesi görünmeyen masaüstünde uygulamayı arayüzden kapatmanın yolu yoktu. Windows'ta davranış değişmedi.
- **`--tepsi-kontrol`:** öz-test simgeyi kapatıp çıkar; kaynaktan çalıştırıldığında süreç artık asılı kalmaz.
- **Güvenlik duvarı kaydı:** kapı değiştirilip "Kuralı güncelle" denildiğinde, eski kapıdaki kural yüzünden günlüğe erken ve yanlış "kural yazıldı" kaydı düşmesi düzeltildi; kayıt artık kural yeni kapıyla tam eşleşince düşer.
- **Aynı güne iki planlı sınav:** ders zillerini tümüyle susturan ikinci sınav artık birinci sınavın anonslarını silmiyor; kuralların sırası sonucu değiştirmiyor. Aynı güne düşen başka bir sınavla saatleri (hazırlık anonsundan süre bitimine) çakışan sınav planı kaydedilmez ("Sınav saatleri çakışıyor").
- **Denetim izi ve olay günlüğü:** saatlik tekrar özeti kaydın nedenini/ayrıntısını koruyor; ağ dinleyicisi hatalarında neden ve dinleyici bilgisi kaybolmuyor; "adres yok", "kapı kullanımda" gibi kodlar ekranda ve dışa aktarımda Türkçe ve tekrarsız; güvenlik duvarı kayıtlarının eylemi ve durumu ile giriş kilidinin türü dışa aktarımda Türkçe; seçili ağ adresi yokken kayıt artık yanıltıcı "soket hatası" yazmıyor.
- **Olay günlüğünü dışa aktarma:** dışa aktarılan dosyada ağ adreslerinin son bölümü gizlenir (ör. `192.168.1.x`); ekrandaki görünüm değişmedi.
- **Yedekten geri yükleme:** yedek yalnız ayar ve ses dosyalarını (`sesler/*.wav`) taşır; ses dışı bir dosya (ör. `profiller.json`) içeren hazırlanmış yedek hiç uygulanmaz ve veri dizininde hiçbir şey değişmez.
- **Kurulum doğrulama betikleri:** Windows ve Linux doğrulama betikleri yerel panel öz-testini (`--panel-kontrol`) de koşar; Linux betiğinde her öz-test 20 saniyeyle sınırlı, asılı kalan öz-test başarısız sayılır.

## 0.9.1 — Yeni sınav anonsu sesi ve görev çubuğu simgesi

- Sınav anonslarının konuşması yenilendi: hazırlık, başladı ve süre bitti anonsları artık ElevenLabs'in doğal Türkçe sesiyle ("Ayça"); çan melodisi ve metinler değişmedi. **Ses: ElevenLabs (elevenlabs.io)** — ücretsiz planla üretildi, ticari olmayan kullanım (SES-KAYNAKLARI.md, NOTICE, Hakkında sayfası). Ham kayıtlar `src/zilsesleri/sinav-anonslari/` altında; paketteki dosyalar `tools/build_exam_announcements.py --konusma-dizini` ile bunlardan yeniden üretilir.
- 0.9.0'dan yükseltilen kurulumlarda veri dizinindeki sınav anonsları, 0.9.0 paketindeki kaydın birebir kopyasıysa açılışta yeni sesle değiştirilir; **Dosya seç** ile atanmış kendi kayıtlarınıza dokunulmaz.
- **Görev çubuğu simgesi düzeltildi (Windows).** Görev çubuğunda ve başlık çubuğunda Okul Zili simgesi yerine CustomTkinter kütüphanesinin mavi kare simgesi görünüyordu: kütüphane, `iconbitmap` çağrılmamış pencereye 200 ms sonra kendi simgesini basıyor. Pencere simgesi artık pakete gömülü `.ico` dosyasından `iconbitmap` ile verilir; diyaloglar da aynı simgeyi alır.
- **Akademik takvim penceresi** tarihleri artık diğer pencereler gibi `gg.aa.yyyy` biçiminde gösterir ve okur (önceden `YYYY-AA-GG` istiyordu; eski biçim de kabul edilir).
- Belgelerdeki eski ekran adları güncel arayüzle eşitlendi (Sistem kontrolü, Ders zilleri, Yönetim menüsü); site için ekran görüntüsü aracı (`tools/site_ekranlari.py`).
- Bu sürüm, 0.9.0'daki güncelleme denetiminin ilk gerçek sınamasıdır: kurulu 0.9.0 yeni sürümü kenar çubuğunda bildirir.

## 0.9.0 — Otomatik başlatma onarımı, güncelleme denetimi ve sınav planı

- **Otomatik başlatma düzeltildi (Windows).** 0.8.0 kurucusu "oturum açılınca başlat" görevini kurulumu başlatan hesapta yönetici yetkisi olmadan yazmaya çalışıyor, tetikleyici "her kullanıcı" olduğu için Windows bunu "Erişim engellendi" ile reddediyor, kurucu da hatayı göstermiyordu: bilgisayar yeniden başladığında Okul Zili açılmıyordu. Görevi artık uygulama kendisi yazar (`OkulZili.exe --otomatik-baslatmayi-kur`), tetikleyici görevi yazan hesaba bağlıdır ve yönetici yetkisi gerekmez; yazılamazsa kurucu uyarır. 0.8.0 kurulu bilgisayara 0.9.0'ı kurmak görevi oluşturur.
- **Sistem kontrolünde "Otomatik başlatma" satırı.** Görev yoksa, devre dışıysa, yalnız prizdeyken başlayacak biçimdeyse ya da başka bir dosyayı gösteriyorsa uyarı verir; **Otomatik başlatmayı onar** düğmesi görevi yeniden yazar. Linux'ta kullanıcıya özel kapatma algılanıp kaldırılabilir; otomatik başlatma girdisi grafik oturumun ekran değişkenlerini kullanıcı hizmetine aktarır.
- **Güncelleme denetimi.** Uygulama haftada en çok bir kez `okulapp.org/okul-zili/surum.json` adresinden yalnız en son sürümün numarasını okur; okul, kişi, bilgisayar ya da kurulu sürüm bilgisi gönderilmez, hiçbir şey kendiliğinden indirilip kurulmaz. Yeni sürüm varsa kenar çubuğunda **Yeni sürüm** düğmesi ve tepside bir bildirim görünür; Hakkında sayfasında **Şimdi denetle** ve **İndirme sayfası** düğmeleri vardır. Otomatik denetim Temel ayarlar'dan kapatılabilir. Çevrimdışı ilkesinin bilinçli üçüncü istisnasıdır (MIMARI.md).
- **Sınav planı.** Tatil ve törenler sayfasında **Sınav planla**: sınav haftasının tarih aralığı, günleri, oturum saatleri ve süreleri girilir. Her oturumda ders zili yerine çan melodisiyle başlayan üç anons çalar: hazırlık ("Sevgili öğrenciler, sınav birazdan başlayacaktır. Lütfen salondaki yerlerinizi alınız."), başlangıç ("Sınavınız başlamıştır. Hepinize başarılar dileriz.") ve süre bitti ("Sınav süresi sona ermiştir. Lütfen kalemlerinizi bırakınız."). Hazırlık anonsunun kaç dakika önce çalacağı ayarlanır (varsayılan 5, 0 = yok). Sınav penceresi dışındaki ders zilleri isteğe bağlı olarak çalmaya devam eder; pencerede canlı önizleme vardır. Anonslar pakete gömülüdür, Sesler sayfasından kendi kaydınızla değiştirilebilir.
- **Arayüz.** Sistem kontrolünde iç kimlikler yerine Türkçe ses adları ve yeni "Akademik takvim" denetimi (takvim yoksa tatillerde de zil çalar; ders yılı bittiyse yeni dönemde zil çalmaz); olay günlüğünde gg.aa.yyyy saat ve Türkçe olay adları, en yeni kayıt görünür; üst çubukta yetkiye göre yalnız **Giriş** ya da yalnız **Kilitle**; menüdeki "Haftalık program" sayfa başlığıyla aynı adı aldı (**Ders zilleri**); **Sıfırla ve yeniden oluştur** ile **Sil** çerçeveli tehlike düğmesi oldu, Düzenle/Sil seçim yokken kapalı; Sesler sayfasında birincil eylem **Seçili sesi dene**; tam günde kullanılmayan oturum seçici gizlendi; boş tatil/tören tablosu için açıklama, tanımsız ya da süresi geçmiş akademik takvim için **MEB takvim şablonunu yükle** düğmesi.
- Zamanlayıcı durum dosyasının yedi günlük budaması zamanlayıcının saatine bağlandı (sahte saatli üç test 14.09.2026'dan beri duvar saati yüzünden düşüyordu; zil davranışı değişmez).
- Eski ayar dosyalarına yeni paket sesleri (sınav anonsları) açılışta varsayılan yollarıyla eklenir; var olan atamalara dokunulmaz. Planı olmayan eski tip sınav kuralları önceki gibi çalışır.

## 0.8.0 — İkinci denetim düzeltmeleri: zil motoru, görünürlük, paketleme

04.09.2026 sağlık denetiminin (DEGERLENDIRME-VE-PLAN.md, D1–D15) Faz 6–8 uygulaması. Davranış ve dosya biçimi değişiklikleri içerdiği için küçük sürüm numarası yükseltildi.

- **Zil motoru:** olay kimliği kaynak kural adından bağımsız (gün içinde tören eklemek tolerans içindeki zili ikinci kez çaldırmaz, ertelemeyi düşürmez); kural çözümü iki katmanlı (temel kural + üzerine bindirilen tüm törenler: aynı gün iki tören, tatilde yalnız tören, kısaltılmış/telafi günü korunur); durum dosyası yazılamasa da ziller çalar ve durum bir kez uyarılır, kayıtlar zaman damgalı ve yedi gün saklanır, bozuk dosya karantinaya alınır; uzun tören/ikaz yayını ya da elle yayın sırasında vadesi gelen zil yayın bitince çalar; duraklatma sessize almayla aynı sözleşmede; ses düzeyi ölçekleme önbelleği ve açılışta ısıtma.
- **Görünürlük ve yetki:** kaçırılan/bekletilen/sessize alınan/duraklatılmış zil ve uyku uyarıları panelde "UYARI" satırı ve tepsi bildirimi olarak görünür, panel "Uyarı var" der; günlük sayfası mesajı gösterir; **Kilitle** düğmesi; sesi durdurma, yönetim merkezi ve profil yöneticisi yetki denetler; cihaz kutuları salt seçim; ön kontrol beş dakikada bir arka planda yenilenir; Linux'ta çarpı görev çubuğuna küçültür; bozuk profil dosyası karantinaya alınır; yedek geri yükleme atomik.
- **Paketleme ve derleme:** deb'deki gömülü kütüphaneler `/usr/lib/okul-zili/vendor` altına (Debian `python3-packaging` çakışması kalktı), `md5sums` ve `Installed-Size`; `tzdata` açık bağımlılık; `build.ps1` Python 3.12'yi zorunlu kılar ve paket içinde saat dilimi verisini doğrular; EXE ve kurucuda sürüm bilgisi; Inno görev kaydı kurulumu başlatan hesapta, yükseltmede çalışan uygulama durdurulur; CI Ubuntu 3.10/3.11/3.12 + Windows 3.12; cffi/tzdata/Roboto lisansları.
- Uygulama yükseltmesinden sonraki ilk açılışta günün geçmiş olayları bir kez sessizce eşitlenir ("Çalışma durumu eşitlendi" bilgi kaydı); zil davranışı değişmez.

## 0.7.1 — İlk kurulum, ikili eğitim ve pencere düzeltmeleri

- **Giriş sonrası pencere açık kalıyor.** PIN girildikten sonra ana pencere kendiliğinden sistem tepsisine düşüyordu; CustomTkinter, Windows'ta başlık çubuğu rengini ilk `mainloop()` içinde uygularken pencereyi gizleyip geri açmıyordu. Pencere artık giriş penceresi kapanmadan önce görünür duruma alınıp CTk'ye tanıtılıyor. Çarpı düğmesi eskisi gibi uygulamayı kapatmıyor: zil sistemi sistem tepsisinde çalışmaya devam ediyor, tepsiden geri çağrılan pencere gizlenmeden önceki boyutunda açılıyor.
- **İlk kurulum yalnız okul bilgisini soruyor.** Okul adı ve zil ses çıkışı dışındaki alanlar kaldırıldı; uygulama kurulumdan sonra doğrudan "Ders zilleri" sayfasında açılıyor ve zil düzeni orada tam gün ya da ikili eğitim seçilerek kuruluyor.
- **Ders zilleri sayfasına "Sıfırla ve yeniden oluştur" eklendi.** Seçili günün ya da tüm haftanın zil saatleri ve periyotları tümüyle silinip girilen düzenle sıfırdan oluşturulabiliyor. Elle eklenen anons/tören olaylarının silinmesi isteğe bağlı; tatil ve tören kuralları korunuyor. Varsayılan saatlerin temizlenememesi sorunu böylece giderildi.
- **İkili eğitimde oturum çakışması giderildi.** Öğleden sonra oturumu artık kayıtlı eski değerlerden değil formdaki güncel sabah oturumundan türetiliyor; oturumlar arasında geçerken yapılan düzenlemeler korunuyor. Kaydetme sırasında yine de çakışma oluşursa uygulama, öğleden sonrayı sabahın bitişinden sonraya taşıyan hazır bir düzeltme öneriyor.
- **PIN oluşturma penceresi yenilendi.** İlk kurulumdaki ve yetki profillerindeki eski Tk giriş kutuları, uygulamanın kart tasarımını, satır içi doğrulamayı ve iki alanlı tek pencereyi kullanan `PinDialog` ile değiştirildi.

## 0.7.0 — Gözetimsiz çalışma, Pardus paketi ve tek doğruluk kaynağı

- Uygulama artık giriş beklemeden salt görüntüleme yetkisiyle açılır: elektrik kesintisi sonrası ziller PIN girilmeden çalar, giriş yalnız yetki yükseltir. Başlığa çalışırken giriş yapmayı sağlayan **Giriş** düğmesi eklendi.
- Linux paketi temiz Pardus/Ubuntu kurulumunda çalışır hâle getirildi: arayüz kütüphaneleri (`customtkinter`, `darkdetect`, `packaging`) pakete gömüldü; kurulum internet bağlantısı gerektirmez.
- Linux'ta ses çalma zaman aşımı dosya süresinden türetilir; üç dakikalık AFAD ikazları ve uzun tören kayıtları artık ortadan kesilmez.
- Bilgisayarın uykudan uyanması artık yanlış "saat sıçraması" kritik uyarısı üretmez.
- Elle eklenen anons/tören olayları ders akışından ayrı bir "ek olaylar" listesinde tutulur (şema v7); ayar kaydı veya programın yeniden üretimi bu olayları silemez. Program sayfasındaki yeni **Ek olaylar** penceresi bu olayları listeler, düzenler ve siler. v6 ayar dosyası ilk açılışta kayıpsız taşınır.
- "Tatil veya istisna ekle" ve "Zil ekle" pencereleri modern tasarıma geçti: Türkçe tür/ses/oturum etiketleri ve gg.aa.yyyy tarih girişi.
- Çalma sırasında ses cihazı kaybolursa yedek bip varsayılan çıkışta bir kez daha denenir.
- Giriş ekranına profil bazlı kalıcı hatalı deneme sayacı ve artan bekleme süresi eklendi; yönetici PIN'i artık en az 6 hanedir. `profiller.json` POSIX sistemlerde 0o600 izniyle yazılır.
- Testler her değişiklikte GitHub Actions üzerinde Ubuntu ve Windows'ta otomatik koşar; sürüm numarası tek kaynaktan okunur.
- Ses kaynakları ve telif belgeleri tek tutarlı hikâyeye indirildi; `NOTICE` paketteki tüm kayıtları kapsar.
- Not: Sürüm geçmişindeki hatalı "1.0.0" girdisi, yayımlandığı gerçek sürüm olan 0.5.1 olarak düzeltildi.

## 0.6.2 — Ders zilleri sayfasında tek genel kaydırma

- Ders zilleri sayfasının başlık, otomatik hesaplama formu ve sonuç tablosu tek bir genel dikey kaydırma yüzeyine alındı.
- Sonuç tablosunun erişilmesi zor iç kaydırma çubuğu kaldırıldı; tablo bütün satırlarını açar ve sayfa kaydırmasıyla birlikte hareket eder.
- Paketli Windows arayüz kontrolü artık sayfanın genel kaydırma kullandığını ve tabloda ikinci bir dikey kaydırma bulunmadığını doğrular.

## 0.6.1 — Pencere güvenliği, uzun ara ve tören akışı

- Zil saatleri dâhil bütün kipli pencereler görünür olmadan uygulama girişini kilitlemeyecek ortak bir pencere yaşam döngüsüne geçirildi.
- İkili eğitimde sabah ve öğleden sonra oturumlarına ayrı ayrı, blok sınırında uzun teneffüs tanımlamak için alanlar ve açıklamalar netleştirildi.
- Ana sayfadaki tören provası akışına **Saygı + marş** seçeneği eklendi.
- İlk dakikası sessiz kalan eski **Saygı duruşu + İstiklâl Marşı** kullanıcı kopyası, yüklenen örnek paketle bir kez güvenle yenilenir; sesli özel kullanıcı dosyaları korunur.
- Pardus için tek `all` mimarili Debian paketi üretilir.

## 0.6.0 — Kaynak ses paketi ve ana ses kontrolü

- Kullanıcının `src/zilsesleri` klasörüne eklediği MEB, Cumhurbaşkanlığı, AFAD ve tören kayıtları PCM WAV biçimine dönüştürülerek çevrimdışı pakete gömüldü.
- Yeni MEB öğrenci, öğretmen ve anonssuz zil kayıtları varsayılan yapıldı; değiştirilmemiş eski varsayılanlar ilk açılışta güvenle yükseltilir, kullanıcı dosyaları korunur.
- MEB ve Cumhurbaşkanlığı marş seçenekleri, 10 Kasım birleşik akışı ve AFAD ikazları ana sayfadaki tören/tatbikat bölümüne eklendi.
- AFAD ve yerel tatbikat sesleri ders zillerinden düşük kalmayacak seviyeye getirildi.
- Yönetim merkezindeki okul ve cihaz ayarlarına %0–100 ana zil ses düzeyi çubuğu eklendi.
- Yapılandırma şeması v6'ya yükseltildi.

## 0.5.1 — Final masaüstü düzeni ve güvenli yayın katmanı

- Giriş penceresi Windows ekran ölçeklemesinde eylem düğmelerini gizlemeyecek şekilde büyütüldü; profil ve PIN alanları eşit yüksekliğe getirildi.
- Haftalık programda otomatik hesaplama bölümü sonuç tablosunun üstüne alındı ve iç içe kaydırma kaldırıldı.
- Teneffüs müziği ayrı, düşük öncelikli oynatıcıya taşındı; varsayılan kapalı, varsayılan ses %20 ve güvenli üst sınır %40'tır.
- Teneffüs müziği sıradaki zilden bir saniye önce ve her türlü elle/tören/tatbikat yayınında otomatik kesilir.
- Kamu malı Bach ve Beethoven bestelerinden uygulama tarafından sentezlenen iki sözsüz parça çevrimdışı havuza eklendi.
- AFAD'ın resmî tarifine göre üç dakikalık sarı, kırmızı ve KBRN ikazları çevrimdışı sentezlenir; okul içi tatbikat seslerinden ayrı gösterilir.
- Uzun sirenlerin ilk kurulum üretimi döngü önbelleklemesiyle hızlandırıldı; sürekli çalışan zamanlayıcıya ek periyodik yük getirmez.
- Yapılandırma şeması v5'e yükseltildi; eski kurulumlar müzik kapalı kalacak şekilde otomatik taşınır.

## 0.5.0 — Blok içi sınıf değişim zili

- Blok derslerin içindeki her normal ders sınırına ayrı bir “blok içi sınıf değişimi” olayı eklenir.
- Bu olay normal teneffüs süresi oluşturmaz ve MEB teneffüs zilinin tam beş saniyelik kısa sürümünü çalar.
- Kısa zil oturum bazında açılıp kapatılabilir ve kullanıcı tarafından ayrı bir ses olarak değiştirilebilir.
- Haftalık program tablosunda blok içi kısa zil saatleri ayrı bir sütunda görünür.
- Tekli eğitimde girilen blok düzeninin kaybolmasına neden olan kayıt eksikliği giderildi.

## 0.4.2 — Windows pencere yaşam döngüsü düzeltmesi

- “Günlere uygula” penceresinin kısa süre görünüp kaybolmasına neden olan üst üste binmiş CustomTkinter başlık çubuğu işlemleri giderildi.
- Pencere artık gizli olarak hazırlanıyor ve Windows başlık işlemleri tamamlandıktan sonra tek seferde görünür hale getiriliyor.
- Yardımcı pencere ana uygulamanın girişini kilitlemiyor; beklenmeyen bir pencere yöneticisi davranışında bile ana ekran kullanılabilir kalıyor.

## 0.4.1 — Günlere uygulama kararlılık düzeltmesi

- “Günlere uygula” penceresinin ana pencerenin arkasında kalıp uygulamayı kilitlenmiş gibi göstermesi düzeltildi.
- Pencere artık tamamen oluşturulduktan sonra ana pencerenin üzerinde ortalanıyor, odağı alıyor ve ardından güvenli biçimde kipli hale geliyor.
- Gün programını kopyalama işlemi arayüzden ayrılarak doğrulanan ve test edilen tek bir işleme dönüştürüldü.
- İkili eğitim ve blok ders ayarlarının seçilen günlere eksiksiz kopyalanması güvence altına alındı.
- Yapılandırma diske kaydedilemezse bellekteki değişiklik geri alınıyor ve mevcut program korunuyor.

## 0.4.0 — İkili eğitim ve blok dersler

- Günler tekli veya sabah/öğleden sonra iki oturumlu eğitim modeliyle düzenlenebilir.
- Her oturumun başlangıç saati, ders sayısı, süreleri ve öğrenci zili farkı bağımsızdır.
- `2+2+1+1` gibi blok desenleriyle blok içinde gereksiz ara zilleri kaldırılır.
- Oturum çakışması, aynı dakikadaki geçiş zilleri, blok içine yerleştirilen öğle arası ve kısa teneffüsler kaydetmeden önce engellenir.
- Program tablosu oturum ve blok adlarını birlikte gösterir; uzun çizelgelerde kendi kaydırma çubuğunu kullanır.
- Şema v4 eski tekli eğitim programlarını değiştirmeden açar ve gerektiğinde çoklu oturum yapısına geçirir.
- 124 otomatik test ve gerçek Windows arayüz doğrulaması tamamlandı.

## 0.3.2 — Derli toplu ve uyarlanabilir ana sayfa

- Ana sayfa kartları geniş ekranda tek bakışta görülecek biçimde sıkılaştırıldı.
- Pencere daraldığında özet, eylem ve operasyon kartları taşmak yerine otomatik olarak alt satırlara geçiyor.
- Kaydırma çubuğu yalnızca içerik gerçekten pencereye sığmadığında gösteriliyor.
- Geliştirici kartındaki ad, açıklama ve iletişim düğmesi açık/koyu tema renkleriyle uyumlu hale getirildi.

## 0.3.1 — Gömülü MEB ders zilleri

- Önceki kurulumda kullanılan öğrenci, öğretmen ve teneffüs zilleri çevrimdışı paket varlıklarına eklendi.
- Öğrenci ve teneffüs zilinin aynı kaydı paylaşması sayesinde paket içinde gereksiz dosya tekrarı önlendi.
- Yeni kurulumlarda bu kayıtlar **MEB Resmî Zil Sesleri** grubunun varsayılanları olarak hazırlanır.
- Mevcut kurulumlarda kullanıcının seçtiği sesler yükseltme sırasında korunur.
- **MEB sesini yükle / geri al** işlemiyle paket kaydı daha sonra yeniden etkinleştirilebilir.

## 0.3.0 — Profesyonel arayüz ve işletim güvenliği

- Açık tema varsayılan yapıldı; koyu tema kalıcı bir kullanıcı seçeneği olarak eklendi.
- Yazı, tablo satırı ve kontrol boyutları yüksek DPI ekranlar için büyütüldü.
- Ana pencereye Windows büyütme, F11 tam ekran ve Escape ile çıkış desteği eklendi.
- Ders programı tablosu ile otomatik hesaplama alanı taşma üretmeyecek biçimde düzenlendi.
- Ana sayfaya onay korumalı tören provası ve tatbikat kontrolleri eklendi.
- Yönetim işlemleri tek bir profesyonel yönetim merkezinde toplandı.
- Ses önizlemesi ve senaryolar için merkezi durdurma güvenliği güçlendirildi.
- PolyForm Noncommercial License 1.0.0 hakkında ve lisans ekranına işlendi.

## 0.2.0 — Akıllı ders programı ve akademik takvim

- Gün bazlı ders başlangıcı, ders/teneffüs/öğle sürelerinden otomatik zil üretimi
- Öğrenci zilinin isteğe bağlı olması ve dakika farkının ayrıca ayarlanması
- Ders satırı temelli yönetim tablosu, tek güne düzeltme ve seçili/tüm günlere kopyalama
- Şema v3 ile ders yılı, dönemler, ara tatiller ve Ramazan/Kurban tarihleri
- 2429 sayılı Kanuna göre sabit resmî tatiller, 28 Ekim ve dinî bayram arifelerinde saat 13.00 kuralı
- MEB 2025-2026 ve 2026-2027 çalışma takvimi ile Diyanet bayram tarihlerinden düzenlenebilir başlangıç şablonları
- Koyu lacivert ve turkuaz ağırlıklı yenilenmiş yönetim görünümü
- Doğrudan MEB kurumu adresi doğrulanan seslerin “MEB Resmî Zil Sesleri” olarak ayrılması
- Eski v1/v2 ayarlardan kayıpsız v3 geçişi ve mevcut zil saatlerinden ders yapısını çıkarma
- 90 otomatik birim ve bütünleşme testi

## 0.1.0 — Faz 1 MVP

Bu sürüm, okulda çevrimdışı kullanılabilecek ilk kurulum adayıdır.

### Tamamlananlar

- Haftalık zil şeması, manuel düzenleme, tatil ve telafi günü yönetimi
- Tören, sınav, kısaltılmış gün ve ikili öğretim kuralları
- Sistem tepsisi, hızlı ders zili, beş dakika erteleme ve gün sonuna kadar susturma
- Ses cihazını her çalmadan önce doğrulama ve dosya hatasında gömülü yedek bip
- Açılış ön kontrolü, kalıcı çalışma durumu ve yerel olay günlüğü
- PIN rolleri, güvenli yedekleme, ses testi ve Türkçe belgeler
- Windows onedir/kurulum paketi ile Linux `.deb` paketi
- İlk kurulum ve profil pencerelerini görünür başlangıç taşıyıcısında açma; ikinci başlatmada çalışan pencereyi öne getirme

### Otomatik doğrulama

- 76 birim ve bütünleşme testi
- Bir tam öğretim yılı olay simülasyonu
- Şema v1 → v2 göçü, öncelik, gece yarısı, artık yıl, uyku/uyanma ve ses sıralaması testleri
- Paketlenmiş Windows uygulamasında paket, başlangıç görünürlüğü, tepsi ve arayüz açılış kontrolleri
- İlk kurulum ekranı, ayrı anons cihazı, tekdüze saat ayrımı ve varsayılan çıkışta yedek bip
- Olay kimlikli pilot günlüğü ve beş günlük çift/sessiz hata denetleyicisi
- Windows 11 x64 üzerinde paket üretim kontrolü
- Windows 11 üzerinde gerçek kurulum, oturum açma görevi ve bataryada çalışma ayarları

### Saha doğrulamasında kalanlar

- Windows 10, Pardus 23 ve Ubuntu 22.04+ üzerinde gerçek kurulum
- PipeWire ve PulseAudio ile gerçek ses çıkışı
- USB ses kartı çıkarma/takma ve amplifikatör-hoparlör hattı testi
- Beş okul günü pilot kullanım ve yeniden başlatma/elektrik kesintisi gözlemi
- Kod imzalama; 0.1.0 kurucusu imzasız olduğundan SmartScreen uyarısı gösterebilir

LAN arayüzü, dış sistem entegrasyonu, çevrimdışı TTS ve teneffüs müziği Faz 3 kapsamındadır ve bu sürümde yoktur.
