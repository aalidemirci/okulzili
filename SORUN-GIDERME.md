# Sorun Giderme

## Ses gelmiyor

1. Amplifikatörün açık, doğru girişin seçili ve ses seviyesinin uygun olduğunu kontrol edin.
2. USB ses kartını çıkarıp aynı bağlantı noktasına yeniden takın.
3. **Sistem kontrolü → Ses cihazı** satırını inceleyin.
4. Ders zilini elle deneyin. Normal dosya eksik/bozuksa yedek bip duyulmalı ve olay günlüğünde kritik kayıt görünmelidir.
5. Seçili USB cihazı kaybolursa uygulama erişilebilir varsayılan çıkışta yedek bip dener. Bip bilgisayarın kendi hoparlöründen geliyorsa USB kartı yeniden takıp **Yönetim → Okul ve cihaz ayarları** bölümünden cihazı tekrar seçin.
6. Hiçbir ses çıkışı yoksa yazılım fiziksel olarak bip üretemez; kalıcı görsel alarm gösterir. Yedek anons yöntemini kullanın.
7. Linux'ta `paplay`, `pw-play` veya `aplay` araçlarından en az birinin kurulu olduğunu doğrulayın. Uygulama sırayla dener; biri ses sunucusuna bağlanamazsa diğeri kullanılır.

## Saat kaymış

1. Windows/Linux tarih, saat ve saat dilimini kontrol edin; saat dilimi `Europe/Istanbul` olmalıdır.
2. Ağ saati kullanılıyorsa eşitlemenin başarılı olduğunu doğrulayın.
3. Uygulamayı yeniden açın ve **Sistem kontrolü** sayfasını yenileyin.
4. Saat ileri/geri büyük sıçrama yaptıysa **Olay günlüğü** sayfasında “sıçrama” diye arayın. Saat geri alındıysa henüz gelmemiş ziller kendiliğinden yeniden sıraya girer; bunu bir uyarı bildirir.
5. Saat düzeltilene kadar zilleri duraklatın ve gerekirse elle çalın.

## Zil çalmadı

1. **Zilleri sürdür** düğmesinin görünüp görünmediğine bakın; görünüyorsa zamanlayıcı duraklatılmıştır.
2. Olay günlüğünde “kaçırılan zil”, “ses cihazı” veya “yedek bip” kaydını arayın.
3. Bilgisayarın olay saatinde uyuyup uyumadığını kontrol edin. Tolerans süresini aşan eski ziller topluca çalınmaz.
4. **Ders zilleri** sayfasında doğru günün ve saatin bulunduğunu doğrulayın.
5. Aynı tarih için tatil/istisna kaydı olup olmadığını kontrol edin.

## Program açılmadı

1. Windows'ta Başlat menüsünden **Okul Zili** uygulamasını açın.
2. Görev Zamanlayıcı'da “Okul Zili” görevinin etkin olduğunu kontrol edin.
3. Linux'ta `systemctl --user status okul-zili.service` komutunu çalıştırın.
4. Diskte en az 100 MB boş alan bulunduğunu doğrulayın.
5. Yapılandırma hatası gösteriliyorsa `%LOCALAPPDATA%\OkulZili` veya `~/.local/share/okul-zili` içindeki `.bak` dosyasını koruyup teknik sorumluya iletin.

## Sistem tepsisi görünmüyor

1. Windows'ta görev çubuğundaki gizli simgeler okunu açın ve Okul Zili simgesini görünür alana sürükleyin.
2. Linux'ta masaüstü ortamının AppIndicator veya sistem tepsisi desteğinin etkin olduğunu kontrol edin.
3. `python3-pil`, `python3-pil.imagetk`, `python3-six`, `python3-xlib`, `python3-gi` ve `gir1.2-ayatanaappindicator3-0.1` paketlerinin kurulu olduğunu doğrulayın.
4. Tepsi açılamasa bile ana pencere ve zamanlayıcı çalışır. **Olay günlüğü** sayfasında “tepsi” diye arayın; “Sistem tepsisi hatası” satırı nedeni yazar.

## Panelde "Kaçırılan zil" uyarısı var

1. Uyarıdaki saat ve zil adına bakın. Bilgisayar o saatte uykuda, kapalı ya da ziller duraklatılmış/sessize alınmış olabilir; olay günlüğündeki `zil_sonucu` satırı nedeni yazar.
2. "Başka bir ses çaldığı için bekletildi" uyarısı normaldir: uzun bir yayın sürüyordu, zil yayın bitince çalmıştır.
3. "Çalışma durumu dosyası yazılamadı" uyarısı görünüyorsa diskte yer açın ve veri dizininin yazılabilir olduğunu doğrulayın; ziller çalmaya devam eder ama yeniden başlatmada bugünkü ziller tekrar çalabilir.
4. Durumu gördükten sonra **Uyarıları onayla** ile kutuyu temizleyin.

## Yönetici PIN'i unutuldu

PIN'ler yalnız karma olarak saklanır; geri okunamaz. Tek yol profil dosyasını kaldırmaktır:

1. Uygulamayı tepsi menüsünden tamamen kapatın (ya da Görev Yöneticisi'nden sonlandırın).
2. Windows'ta `%LOCALAPPDATA%\OkulZili`, Linux'ta `~/.local/share/okul-zili` dizinindeki `profiller.json` dosyasını **silmeyin**, adını `profiller.json.eski` yapın.
3. Uygulamayı açın; ilk kurulumdaki gibi yeni yönetici PIN'i istenir. Nöbetçi ve görüntüleme PIN'lerini **Yönetim → Yetki profilleri** bölümünden yeniden tanımlayın.

Bu işlem zil programını, sesleri ve günlükleri etkilemez. PIN'in bir güvenlik sınırı değil caydırıcılık olduğunu unutmayın: veri dizinine yazabilen herkes aynı yolu kullanabilir; bilgisayarın kendi kullanıcı hesabı ve fiziksel erişimi asıl korumadır.

## Yerel panel açılmıyor ("Kapı kullanımda")

**Sistem kontrolü** sayfasında "Yerel panel başlatılamadı: Kapı 8765 kullanımda." yazıyorsa aynı kapıyı bilgisayardaki başka bir program kullanıyordur. Ziller bundan etkilenmez.

1. Yönetici profiliyle **Yönetim → Yerel panel** bölümünü açın.
2. **Kapı numarası** alanına 1024–65535 arasında başka bir sayı yazın (ör. 8766) ve **Kapıyı kaydet**e basın; panel yeni kapıda kendiliğinden başlar.
3. Tarayıcıdaki yer imini yeni adresle (`http://127.0.0.1:<kapı>`) güncelleyin.

Panel sayfası tarayıcıda hiç açılmıyorsa: üst çubukta **Yerel panel AÇIK** rozetinin durduğunu, adresi doğru yazdığınızı (`http://127.0.0.1:<kapı>` yalnız zil bilgisayarının kendi tarayıcısında açılır; başka bilgisayardan açmak için aşağıdaki "Panel başka bilgisayardan açılmıyor" bölümüne bakın) ve adresin `http://` ile başladığını (`https://` değil) denetleyin. "Panel ayar dosyası okunamadı" uyarısı çıktıysa panel güvenlik gereği kapatılmıştır; bozuk dosya veri dizininde `uzak-erisim.json.bozuk-<tarih>` adıyla durur. Parolayı yeniden belirleyip paneli yeniden açın.

## Panel başka bilgisayardan açılmıyor

Önce zil bilgisayarına bakın: üst çubukta kırmızı **Ağ paneli AÇIK · adres:kapı** rozeti duruyor mu? Rozet **Yerel panel AÇIK · kapı N** diyorsa panel okul ağında dinlemiyordur (aşağıda 1. ve 3. madde). Rozet hiç yoksa panel kapalıdır.

1. **Panel ağa açık değil.** **Yönetim → Yerel panel**de kapsam **Yalnız bu bilgisayar** ise ya da durum satırı "Ağ erişimi kapalı: …" diyorsa nedeni yanında yazar: risk bilgilendirmesi onaylanmamıştır (ya da metin bir güncellemeyle değişmiştir, yeniden onay ister), ağ adresi seçilmemiştir ya da izin listesi boştur. KULLANIM.md "Yerel ağ paneli" adımlarını izleyin.
2. **Adres yanlış ya da değişmiş.** Tarayıcıya rozetteki adresin aynısını, başında `http://` ile yazın (`https://` ile açılmaz). Zil bilgisayarının adresi değiştiyse eski yer imi çalışmaz; kalıcı çözüm modemde sabit adres (DHCP rezervasyonu) vermektir. Adres değiştiyse **Yönetim → Yerel panel → Bu bilgisayarın ağ adresi** listesinden yeni adresi seçip kaydedin.
3. **Güvenlik duvarı kuralı yok ya da uygun değil (Windows).** Windows'ta ağ paneli, güvenlik duvarı kuralı kurulmadan **hiç açılmaz**: **Yönetim → Yerel panel** durum satırı "ağ paneli güvenlik duvarı kuralını bekliyor", **Sistem kontrolü → Panel güvenlik duvarı** satırı "güvenlik duvarı kuralı yok; kural kurulana kadar ağ paneli açılmaz" der. **Kuralı kur**a basın ve Windows'un izin penceresinde **Evet**i seçin; kural kurulunca ağ paneli birkaç saniyede kendiliğinden açılır. "İşlem tamamlanmadı" yazıyorsa izin verilmemiştir; yineleyin. Satır "kural devre dışı bırakılmış", "izin vermiyor (engelliyor)", "başka bir kapı için yazılmış" ya da "Ortak ağ profilini de kapsıyor" diyorsa kural Windows ekranından değiştirilmiştir: **Kuralı güncelle** ile yeniden kurun.
4. **Ağ profili "Ortak" (Windows).** Kural yalnız **Özel** ve **Etki alanı** ağ profilinde geçerlidir; bu bilinçli bir güvenlik sınırıdır. Seçili adresin ağı Ortak tanımlıysa Okul Zili ağ panelini hiç açmaz (Ortak ağda dinlemek Windows'un geniş izin isteyen penceresini açabilirdi): durum satırı "ağ … Windows'ta “Ortak” ağ olarak tanımlı" der. Profil okunamazsa panel açılır ama Güvenlik duvarı kartı uyarı gösterir. Zil bilgisayarında **Ayarlar → Ağ ve İnternet → (bağlı olduğunuz ağ) → Ağ profili türü** "Ortak" görünüyorsa ve bu ağ gerçekten okulun kendi iç ağıysa "Özel" yapın. Misafir ya da herkese açık bir ağda profili değiştirmeyin.
5. **Bilgisayar izin listesinde değil.** Kapsam **Yalnız listedeki adresler** ise bağlanmaya çalışan bilgisayarın adresi listede olmalıdır. O bilgisayarın adresi değişmiş olabilir. Zil bilgisayarındaki **Olay günlüğü** sayfasında "Panel bağlantısı reddedildi … izin listesinde yok" satırı bunu doğrular. Liste dışı bilgisayarda sayfa hata iletisi göstermez; bağlantı yanıtsız kapanır.
6. **Bilgisayar okul ağında değil.** Panel yalnız okul içi adreslerden (10.x.x.x, 172.16–31.x.x, 192.168.x.x) gelen bağlantıyı kabul eder; internetten, ev bağlantısından, telefonun mobil verisinden ya da uzak masaüstü/VPN'in genel adresinden açılmaz. Bunu değiştiren bir ayar yoktur. Olay günlüğünde "okul ağı dışından" satırı görünür. `169.254.x.x` ile başlayan adres, o bilgisayarın ağdan adres alamadığını gösterir; önce onun ağ bağlantısını düzeltin.
7. **Başka bir alt ağdasınız.** Güvenlik duvarı kuralı yalnız zil bilgisayarının kendi alt ağına izin verir. İdari bilgisayar başka bir alt ağdaysa (ör. zil bilgisayarı 192.168.1.x, sizinki 192.168.2.x) ya da kablosuz ağ "misafir yalıtımı" kullanıyorsa bağlantı kurulamaz; bu durumda paneli zil bilgisayarıyla aynı ağdaki bir bilgisayardan kullanın.
8. **Windows'un kendi kuralları engelliyor ya da gereğinden geniş izin veriyor.** Kuralsız bir program ağda dinlemeye başladığında Windows "Windows Güvenlik Duvarı bu uygulamanın bazı özelliklerini engelledi" penceresini gösterir. Okul Zili bu pencere çıkmasın diye ağda dinlemeye kuraldan sonra başlar; yine de pencere bir kez çıkmış ve yanıtlanmışsa Windows program adına kendi kurallarını yazmıştır ve bunlar **Kuralı kur / Kuralı kaldır** ile değişmez. Pencere çıkarsa **İptal** iki seçenekten dar olanıdır (hiçbir şeyi gereğinden geniş açmaz), ama o da bir kural yazar. **İptal** denmişse bir **engelleme** kuralı kalır; engelleme izinden üstündür, bu yüzden kart "uygun" dese de panel ağdan açılmaz. **Erişime izin ver** denmişse programa bütün kapılar için (işaretlendiyse Ortak ağlarda da) izin verilmiştir; bu, Okul Zili'nin kurduğu dar kuralı anlamsız kılar. İkisinde de: **Windows Güvenliği → Güvenlik duvarı ve ağ koruması → Gelişmiş ayarlar → Gelen Kuralları** ekranında adı "OkulZili" (ya da "okulzili.exe") olan ve adı **Okul Zili Yerel Ag Paneli** OLMAYAN kuralları silin (bilgisayarın yöneticisi yapar), sonra Okul Zili'nde **Kuralı güncelle**ye basın.
9. **Başka bir güvenlik yazılımı engelliyor.** Okul Zili yalnız Windows Güvenlik Duvarı kuralını yönetir. Bilgisayarda ayrı bir güvenlik yazılımı varsa onun ayarlarından aynı kapıya, yalnız yerel ağdan izin verilmesi gerekir.
10. **Pardus / Linux.** Güvenlik duvarı (ufw) açıksa kuralı bilgisayarın yöneticisi elle ekler: **Yönetim → Yerel panel → Yönergeyi göster**.

Sayfa açılıyor ama "Panel şu anda çok sayıda bağlantıyla meşgul" diyorsa birkaç saniye sonra yeniden deneyin: bir bilgisayardan aynı anda en çok dört bağlantı kabul edilir.

## "Ağ paneli açılamadı" uyarısı

Bu kritik uyarı, panelin okul ağındaki adresinde dinlemeye başlayamadığını söyler. **Zil bilgisayarının kendi tarayıcısındaki panel ve ziller çalışmaya devam eder.**

1. **"Seçili ağ adresi (…) bu bilgisayarda bulunamadı."** Ağ kablosu çıkmış, Wi-Fi kopmuş ya da bilgisayarın adresi değişmiştir. Bağlantı geri gelince ağ paneli yarım dakika içinde kendiliğinden açılır; beklemeden denemek için **Yönetim → Yerel panel → Ağı yeniden dene**ye basın. Adres kalıcı olarak değiştiyse aynı pencerede **Bu bilgisayarın ağ adresi** listesinden yeni adresi seçip **Erişim ayarını kaydet**e basın, sonra modemde sabit adres tanımlayın. Panel hiçbir durumda "bütün adreslerde" dinlemeye geçmez.
2. **"Ağ adresinde (…) kapı … kullanımda."** Aynı kapıyı başka bir program kullanıyordur. **Kapı numarası**nı değiştirip **Kapıyı kaydet**e basın; ardından güvenlik duvarı kuralını güncelleyin (pencere önerir; Windows'ta ağ paneli kural güncellenene kadar açılmaz) ve yer imlerini yeni adresle değiştirin.
3. Uyarıyı gördükten sonra **Uyarıları onayla** ile temizleyin. Sorun sürüyorsa **Sistem kontrolü → Yerel panel** satırı güncel nedeni gösterir.

## Panelde "Zil çal" düğmeleri kapalı ya da istek reddediliyor

Panelden zil çalma dört durumda bilinçli olarak kapalıdır; sayfa nedeni düğmelerin üstünde yazar:

- **"Bugün zil çalma" açık:** sessize almayı panelden siz açtıysanız **Sessize almayı kaldır** düğmesine basın. Zil bilgisayarından açıldıysa panelden kaldırılamaz (düğme soluktur; "zil bilgisayarından açıldı; panelden kaldırılamaz" iletisi çıkar): zil bilgisayarından kaldırılır. Uygulama yeniden başlatıldıysa sessize alma her durumda zil bilgisayarına ait sayılır.
- **Planlı sınav sürüyor:** sınavın "süre bitti" anonsuna kadar panelden zil çalınamaz; anons ertelendiyse ertelenen saate kadar.
- **Tören, tatbikat ya da planlı anons çalıyor:** yayın bitince düğmeler açılır.
- **Okul saati dışı:** panel, bugünün ilk zilinden 60 dakika önce açılır ve son zilinden 60 dakika sonra kapanır; zil programı olmayan günde (hafta sonu, tatil) gün boyu kapalıdır.

Bu durumların hepsinde zil bilgisayarının kendi penceresinden (**Genel durum → Hızlı eylemler**) zil çalınabilir; kısıt yalnız panel içindir. "Başka bir zil çalıyor; çift çalma engellendi." iletisi ise ayrı bir durumdur: olağan bir zil çalarken ikinci zil başlatılmaz, bitince yeniden deneyin.

## Güvenlik duvarı kuralı duruyor ama panel ağa kapalı

**Sistem kontrolü → Panel güvenlik duvarı** satırı "kural duruyor ama panel okul ağına açık değil" diyorsa paneli ağdan kapatmış ama kuralı kaldırmamışsınızdır. Kural tek başına bir şey açmaz (dinleyen kapı yoktur) ama gereksizdir: **Yönetim → Yerel panel → Kuralı kaldır**a basıp Windows'un izin penceresinde **Evet**i seçin. Kuralı elle görmek isterseniz Windows Güvenlik Duvarı'nın gelen kuralları arasında adı **Okul Zili Yerel Ag Paneli**dir.

## Panel parolası unutuldu

Panel parolası yalnız karma olarak saklanır; geri okunamaz. Zil bilgisayarında yönetici profiliyle **Yönetim → Yerel panel → Parolayı değiştir** ile yeni bir parola belirleyin (eski parola sorulmaz; yönetici PIN'i yeterlidir). Açık panel oturumları kapanır, panele yeni parolayla girilir. Giriş sayfası "Çok fazla hatalı deneme yapıldı" diyorsa aşağıdaki bölüme bakın.

## Panel "Çok fazla hatalı deneme yapıldı" diyor, doğru parolayı kabul etmiyor

Beşinci hatalı denemeden sonra panel her hatada daha uzun bekletir (en çok 5 dakika) ve bekleme sırasında doğru parolayı da denemeden reddeder; giriş sayfası kalan süreyi gösterir. Bu bekleme adrese göredir: aynı bilgisayardan (aynı adresten) yapılan bütün denemeler için ortaktır, başka bilgisayardaki kullanıcıyı bekletmez. Bir adresten son 24 saatte 20 hatalı deneme birikmişse (arada doğru giriş yapılmış olsa da) o adresin her yeni hatalı denemesi yalnız o adresi 5 dakika kilitler; giriş sayfası "bu cihazdan giriş geçici olarak kapatıldı" der.

**Hiç hata yapmadığınız hâlde aynı iletiyi görüyorsanız** ağ kilidi kurulmuştur. Panel okul ağına açıkken iki durumda kurulur: birden çok adresten bir dakika içinde 10'dan çok hatalı deneme gelmişse; ya da son 24 saatte en az dört ayrı adresten toplam 20 hatalı deneme birikmişse — ikinci durumda, henüz beş hata yapmamış herhangi bir adresin **tek bir** hatalı denemesi (sizin ya da bir başkasının yazım hatası da olabilir) kilidi 5 dakikalığına yeniden kurar ve bu durum 24 saat sürer. Ağ kilidi, panele daha önce doğru parolayla girmemiş ağ bilgisayarlarının tümünü kapatır; zil bilgisayarının kendisi ve (uygulama yeniden başlatılmadan) son 24 saatte doğru parolayla girmiş bilgisayarlar etkilenmez. Uygulama her açılışta bu "girmiş bilgisayarlar" listesini sıfırlar; bu yüzden sabah ilk girişte de karşılaşılabilir.

1. Beklemeyi hemen kaldırmak için yönetici profiliyle **Yönetim → Yerel panel → Giriş kilidini sıfırla**ya basın.
2. Uygulama penceresinde "Panele tek bir cihazdan art arda hatalı parola giriliyor", "Panele ağdan kısa sürede çok sayıda hatalı giriş denemesi yapıldı" ya da "son 24 saatte … çok sayıda hatalı giriş denemesi yapıldı" kritik uyarısı çıktıysa uyarı kimin kilitlendiğini de yazar (tek cihaz mı, panele daha önce girmemiş ağ cihazları mı); zil bilgisayarının kendisi ağ kilidinden hiç etkilenmez. Denemeleri siz yapmadıysanız paneli **Paneli kapat** ile kapatın, panel parolasını değiştirin ve **Olay günlüğü** sayfasında "Panel girişi" satırlarına bakın.
3. Panel sayfası "Panel şu anda çok sayıda bağlantıyla meşgul" diyorsa birkaç saniye sonra yeniden deneyin; sürüyorsa paneli kapatıp açın. Ziller bunlardan etkilenmez.

## Pencere kayboldu

1. Windows'ta görev çubuğundaki gizli simgeler okunu açın ve Okul Zili simgesine çift tıklayın.
2. Linux'ta çarpı düğmesi "Pencere küçültülsün mü?" diye sorar; **Evet** dediyseniz pencere görev çubuğundadır, oradan geri açın. Tepsi simgesi masaüstü ortamında görünmüyorsa uygulama yine çalışıyordur; tamamen kapatmak için aynı soruya **Hayır** deyin.
3. Her iki sistemde de uygulamayı Başlat/uygulama menüsünden ikinci kez başlatmak yeni kopya açmaz, çalışan pencereyi öne getirir.

## Kurulumdan sonra otomatik başlamadı (Windows)

0.8.0 kurucusu bu görevi oluşturamıyordu (yetkisiz bağlamda "Erişim engellendi" hatası sessizce yutuluyordu); 0.9.0 ya da sonraki bir sürümü kurmak görevi oluşturur.

1. Okul Zili'ni açın, **Sistem kontrolü** sayfasındaki **Otomatik başlatma** satırına bakın. Uyarı varsa yönetici profiliyle **Otomatik başlatmayı onar** düğmesine basın; görev, o an oturum açmış hesap için yönetici yetkisi istemeden yeniden yazılır.
2. Onarım başarısız olursa zil bilgisayarında günlük kullanılan hesapta oturum açıp kurucuyu yeniden çalıştırın; kurucu görevi kurulumu başlatan hesaba yazar ve yazamazsa uyarı gösterir.
3. Görev Zamanlayıcı'da "Okul Zili" görevini açıp **Tetikleyiciler** sekmesinde "Oturum açıldığında" satırındaki kullanıcı adını denetleyebilirsiniz.
4. Kurulum dizinindeki `Araclar\verify-windows-install.ps1` betiği yönetici PowerShell'de çalıştırıldığında görev tetikleyicisini ve öz-testleri doğrular.

## Tatilde zil çaldı

1. Tatilin başlangıç ve bitiş tarihlerinin doğru olduğunu kontrol edin; iki sınır gün de kapsanır.
2. Aynı gün için daha yüksek öncelikli “tarihe özel program”, sınav ya da telafi kuralı bulunup bulunmadığını inceleyin. Tören kuralı tatili kaldırmaz; tatil günündeki tören yalnız kendi olaylarını çalar.
3. Bilgisayar tarihinin doğru olduğundan emin olun.
4. Olay günlüğü (**Olay günlüğü → Dışa aktar**; dışa aktarılan dosyada ağ adreslerinin son bölümü gizlenir, ör. `192.168.1.x`) ve `ayarlar.json` dosyasının kopyasını teknik sorumluya iletin. Kişisel veri eklemeyin.
5. Sorun çözülene kadar **Zilleri duraklat** eylemini kullanın.
