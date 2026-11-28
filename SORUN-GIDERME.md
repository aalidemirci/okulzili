# Sorun Giderme

## Ses gelmiyor

1. Amplifikatörün açık, doğru girişin seçili ve ses seviyesinin uygun olduğunu kontrol edin.
2. USB ses kartını çıkarıp aynı bağlantı noktasına yeniden takın.
3. **Sistem kontrolü → Ses cihazı** satırını inceleyin.
4. Ders zilini elle deneyin. Normal dosya eksik/bozuksa yedek bip duyulmalı ve olay günlüğünde kritik kayıt görünmelidir.
5. Seçili USB cihazı kaybolursa uygulama erişilebilir varsayılan çıkışta yedek bip dener. Bip bilgisayarın kendi hoparlöründen geliyorsa USB kartı yeniden takıp **Ayarlar** içinden cihazı tekrar seçin.
6. Hiçbir ses çıkışı yoksa yazılım fiziksel olarak bip üretemez; kalıcı görsel alarm gösterir. Yedek anons yöntemini kullanın.
7. Linux'ta `pw-play`, `paplay` veya `aplay` araçlarından en az birinin kurulu olduğunu doğrulayın.

## Saat kaymış

1. Windows/Linux tarih, saat ve saat dilimini kontrol edin; saat dilimi `Europe/Istanbul` olmalıdır.
2. Ağ saati kullanılıyorsa eşitlemenin başarılı olduğunu doğrulayın.
3. Uygulamayı yeniden açın ve **Sistem kontrolü** sayfasını yenileyin.
4. Saat ileri/geri büyük sıçrama yaptıysa olay günlüğünde “saat sıçraması” kaydı aranmalıdır.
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
3. `python3-pil`, `python3-six`, `python3-xlib`, `python3-gi` ve `gir1.2-ayatanaappindicator3-0.1` paketlerinin kurulu olduğunu doğrulayın.
4. Tepsi açılamasa bile ana pencere ve zamanlayıcı çalışır. Olay günlüğünde “sistem tepsisi” kaydının `etkin` değerini inceleyin.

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

Panel sayfası tarayıcıda hiç açılmıyorsa: üst çubukta **Yerel panel AÇIK** rozetinin durduğunu, adresi zil bilgisayarının kendi tarayıcısına yazdığınızı (bu sürümde başka cihazdan açılmaz) ve adresin `http://` ile başladığını (`https://` değil) denetleyin. "Panel ayar dosyası okunamadı" uyarısı çıktıysa panel güvenlik gereği kapatılmıştır; bozuk dosya veri dizininde `uzak-erisim.json.bozuk-<tarih>` adıyla durur. Parolayı yeniden belirleyip paneli yeniden açın.

## Panel parolası unutuldu

Panel parolası yalnız karma olarak saklanır; geri okunamaz. Zil bilgisayarında yönetici profiliyle **Yönetim → Yerel panel → Parolayı değiştir** ile yeni bir parola belirleyin (eski parola sorulmaz; yönetici PIN'i yeterlidir). Açık panel oturumları kapanır, panele yeni parolayla girilir. Giriş sayfası "Çok fazla hatalı deneme yapıldı" diyorsa aşağıdaki bölüme bakın.

## Panel "Çok fazla hatalı deneme yapıldı" diyor, doğru parolayı kabul etmiyor

Beşinci hatalı denemeden sonra panel her hatada daha uzun bekletir (en çok 5 dakika) ve bekleme sırasında doğru parolayı da denemeden reddeder; giriş sayfası kalan süreyi gösterir. Bekleme, bu bilgisayardan yapılan bütün denemeler için ortaktır. Son 24 saatte 20 hatalı deneme birikmişse (arada doğru giriş yapılmış olsa da) her yeni hatalı deneme bütün girişleri 5 dakika kilitler; giriş sayfası "panel girişi geçici olarak kapatıldı" der.

1. Beklemeyi hemen kaldırmak için yönetici profiliyle **Yönetim → Yerel panel → Giriş kilidini sıfırla**ya basın.
2. Uygulama penceresinde "Yerel panele art arda hatalı parola giriliyor" ya da "son 24 saatte çok sayıda hatalı giriş denemesi yapıldı" kritik uyarısı çıktıysa ve denemeleri siz yapmadıysanız paneli **Paneli kapat** ile kapatın, panel parolasını değiştirin ve **Olay günlüğü** sayfasında "Panel girişi" satırlarına bakın.
3. Panel sayfası "Panel şu anda çok sayıda bağlantıyla meşgul" diyorsa birkaç saniye sonra yeniden deneyin; sürüyorsa paneli kapatıp açın. Ziller bunlardan etkilenmez.

## Pencere kayboldu

1. Windows'ta görev çubuğundaki gizli simgeler okunu açın ve Okul Zili simgesine çift tıklayın.
2. Linux'ta çarpı düğmesi pencereyi görev çubuğuna küçültür; görev çubuğundan geri açın. Tepsi simgesi masaüstü ortamında görünmüyorsa uygulama yine çalışıyordur.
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
4. Olay günlüğü ve `ayarlar.json` dosyasının kopyasını teknik sorumluya iletin. Kişisel veri eklemeyin.
5. Sorun çözülene kadar **Zilleri duraklat** eylemini kullanın.
