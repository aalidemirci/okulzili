# Okul Zili — Nöbetçi Öğretmen Hızlı Kılavuzu

## Sabah kontrolü

1. Bilgisayar, USB ses kartı ve amplifikatörün açık olduğunu kontrol edin.
2. Okul Zili penceresinde **Sistem kontrolü** sayfasını açın.
3. Kırmızı **KRİTİK** satır varsa sorunu gidermeden sisteme güvenmeyin. **Otomatik başlatma** satırı uyarı veriyorsa bilgisayar yeniden başladığında zil kendiliğinden açılmaz; yönetici profiliyle **Otomatik başlatmayı onar** düğmesine basın.
4. **Genel durum** sayfasındaki **Sonraki zil** ve **Bugünün zilleri** listesini günlük ders çizelgesiyle karşılaştırın.
5. Gün tören günü ise ertesi/güncel tören dosyalarının hazır olduğuna bakın.

## Gün içinde

- Normal durumda uygulama açık ya da küçültülmüş bırakılır.
- **Genel durum** o anki dersi ya da teneffüsü, bitmesine kaç dakika kaldığını, günün akışını ve bugünün bütün zillerini gösterir. Listede **Çaldı** ve **Çalmadı** bu açılıştan sonra görülen sonuçlardır; uygulama açılmadan önceki ziller **Geçti** diye yazar.
- Sayfalar arasında **Ctrl+1 … Ctrl+8** ile de geçilir.
- Pencerenin kapatma düğmesi uygulamayı sonlandırmaz. Windows'ta pencereyi sistem tepsisine gizler; tepsi simgesine çift tıklayarak yeniden açabilirsiniz. Pardus/Linux'ta (ve tepsi simgesi kullanılamadığında) "Pencere küçültülsün mü?" diye sorar: **Evet** görev çubuğuna küçültür, **Hayır** onayınızla uygulamayı tamamen kapatır.
- Tepsi simgesi mavi ise sistem etkin, gri ise ziller duraklatılmış, kırmızı ise kritik uyarı vardır.
- Hemen zil gerekirse **Genel durum → Hızlı eylemler** bölümündeki **Öğrenci zilini çal**, **Öğretmen zilini çal** veya **Teneffüs zilini çal** düğmesini kullanın.
- Bir zil çalarken ikinci düğmeye basılırsa sistem çift sesi engeller.
- Program geçici olarak durdurulacaksa **Zilleri duraklat** düğmesine basın. İş bitince **Zilleri sürdür** düğmesini unutmayın.
- Ziller duraklatıldığında (kırmızı), **Bugün zil çalma** açıkken (sarı) ya da bir yayın veya teneffüs müziği sürerken, hangi sayfada olursanız olun üstte bir durum şeridi ve üst çubukta bir rozet görünür. Şeritteki **Zilleri sürdür** ve **Sessize almayı kaldır** düğmeleri Genel durumdaki karşılıklarıyla, **Durdur** düğmesi üst çubuktaki **Sesi durdur** ile aynı işi yapar ve aynı yetkiyi ister; **Durdur** çalan yayını ya da teneffüs müziğini keser. Durum ortadan kalkınca şerit kendiliğinden kaybolur. Duraklatma ve **Bugün zil çalma** yalnız ders zillerini değil, planlı anons ve törenleri de durdurur.
- Yaklaşan tek bir olay gecikecekse **Sonraki zili 5 dk ertele** komutunu kullanın. Yeni saat ekranda ve tepside görünür; erteleme uygulama yeniden başlasa da korunur. Bir zil en çok üç kez ve toplamda en çok 30 dakika ertelenebilir; sınır dolunca uygulama nedenini bildirir.
- Günün kalanında hiç zil çalmaması gerekiyorsa **Bugün zil çalma** komutunu kullanın. Bu durumda zamanı gelen olaylar “sessize alma nedeniyle çalınmadı” olarak günlüğe kaydedilir. Aynı komutla sessize alma kaldırılabilir.
- Kırmızı uyarı açılırsa metni not alın; ses dosyası bozuksa sistem yedek bip çalmış olabilir.
- Genel durumun sağ üstündeki durum kartı uyarı gösteriyorsa bir zil kaçırılmış, bekletilmiş, sessize alınmış ya da duraklatma sırasında atlanmış demektir; satırdaki saat ve zil adını günlük ders çizelgesiyle karşılaştırın. Durumu gördükten sonra **Uyarıları onayla** ile kutuyu temizleyin.
- Zilleri duraklattığınız sürede vadesi gelen ziller çalmaz ve sürdürünce topluca çalmaz; her biri "duraklatıldığı için çalınmadı" notuyla panelde ve günlükte görünür.
- Uzun bir yayın sürerken saati gelen zil hemen kaçırılmış sayılmaz, yayının bitmesi beklenir. Programdaki uzun kayıtlardan (İstiklâl Marşı, 10 Kasım akışı) sonra bekleyen ziller sırayla çalar. Elle başlatılan yayın ya da anons (AFAD ikazı, elle başlatılan tören) bitince bekleyen ziller topluca çalmaz: yalnız en son zil çalar, bekleyenler arasında tören varsa tören. On dakikadan uzun bekleyen zil geç çalınmaz, "yayın sürdüğü için çalınmadı" uyarısıyla kaydedilir.
- Bilgisayarın başından ayrılırken üst çubuktaki **Kilitle** düğmesine basın: ziller çalmaya devam eder, yönetim işlevleri yeniden PIN ister. Kilitliyken aynı yerde **Giriş** düğmesi görünür; geri dönünce onunla açın.

## Tatil veya telafi günü ekleme

1. **Tatil ve törenler** sayfasını açın.
2. **İstisna ekle** düğmesine basın.
3. Tatil için ilk ve son tarihi yazın; iki tarih de tatil kapsamındadır.
4. Cumartesi gibi bir telafi gününde **Telafi günü** türünü seçin ve uygulanacak hafta gününü belirtin.
5. Kaydettikten sonra **Sistem kontrolü** sayfasını yenileyin.

Resmî tatiller ve ara tatiller **Akademik takvim** sayfasından gelir. Sayfadaki yıl takviminde bir güne tıklayınca o gün ne çalacağı yazar. Ramazan ve Kurban Bayramı tarihlerini her yıl girin: girilmezse bayramda ders zilleri çalar, **Sistem kontrolü** bunu uyarır. Takvim tanımlı değilse ders zilleri tatillerde de çalar; o sayfadaki **MEB takvim şablonunu yükle** düğmesi ders yılının şablonunu düzenleme penceresinde açar, tarihleri denetleyip kaydedin. Ders yılı bitince Sistem kontrolü yeni yılın takvimini girmenizi hatırlatır; girilmezse yeni dönemde ders zilleri çalmaz.

## Program zili düzenleme

1. **Ders zilleri** sayfasında günü seçin.
2. **Eğitim modeli** alanından **Tam gün** veya **İkili eğitim**'i seçin. İkili eğitime geçtiğinizde öğleden sonra oturumunun başlangıç saati, o an formda duran sabah oturumunun bitişine göre önerilir. Önce **Sabah**, sonra **Öğleden sonra** oturumunu düzenleyin; oturumlar arasında geçerken girdikleriniz korunur.
3. Her oturum için ilk ders, ders sayısı, ders/teneffüs süreleri ve öğrenci zili farkını girin. İkili eğitimde uzun teneffüs her oturum için ayrı ayarlanır: **Uzun ara kaçıncı dersten sonra?** alanına blok sınırındaki ders numarasını, yanındaki alana süreyi yazın; uzun ara yoksa konumu `0` yapın.
4. Normal dersler için **Blok düzeni** alanını boş bırakın. Blok dersler için `2+2+1+1` gibi, toplamı ders sayısına eşit bir desen yazın.
5. Blok içindeki ders sınırlarında öğretmen değişimini bildirmek için **Blok içi sınıf değişim zili** seçeneğini açık bırakın. Bu zil teneffüs oluşturmaz ve beş saniye çalar.
6. **Oturumu hesapla ve kaydet** düğmesine basın. Blok içine düşen uzun aralar kaydedilmez; uzun arayı `2+2+2` düzeninde yalnızca 2. veya 4. ders sonu gibi bir blok sınırına taşıyın. Sabah ve öğleden sonra oturumları çakışıyorsa uygulama öğleden sonrayı sabahın bitişinden sonraya taşımayı önerir; **Evet** derseniz yeni saatle kaydeder.
7. Tablodaki bir satıra çift tıklayarak yalnızca o blok veya dersin üretilmiş zil saatlerini elle düzeltebilirsiniz.
8. **Günlere uygula** ile aynı tam gün/ikili ve blok düzenini seçtiğiniz diğer günlere kopyalayabilirsiniz.

Blok ders sırasında iç ders sınırlarında isteğe bağlı beş saniyelik sınıf değişim zili çalar. Öğrenci zili blok başlamadan belirlenen dakika kadar önce, öğretmen zili blok başlangıcında ve normal teneffüs zili blok bitiminde çalar.

### Zil programını sıfırlama

Varsayılan ya da eski zil saatlerini tek tek düzeltmek yerine tümüyle silip yeniden kurmak için **Sıfırla ve yeniden oluştur** düğmesini kullanın. Açılan pencerede:

1. Eğitim modelini (**Tam gün** veya **İkili eğitim**) ve sıfırlama kapsamını (hafta içi, tüm hafta ya da yalnız seçili gün) belirleyin.
2. Ders akışı değerlerini girin. İkili eğitimde **Sabaha göre hesapla** düğmesi öğleden sonra oturumunun başlangıcını sabah oturumunun bitişinden türetir.
3. Elle eklediğiniz anons ve tören olaylarının da silinmesini istiyorsanız ilgili anahtarı açın; kapalı bırakırsanız bu olaylar korunur.
4. **Sıfırla ve oluştur** düğmesine basın. Kapsamdaki günlerin bütün zil saatleri ve periyotları silinip yeniden üretilir. Tatil, telafi ve tören kuralları bu işlemden etkilenmez.

> Sıfırlama geri alınamaz. İşlemden önce **Yönetim → Yedekleme ve geri yükleme** ile bir yedek almanız önerilir.

## Teneffüs müziği

**Sesler ve sirenler** sayfasındaki **Teneffüste hafif müzik** seçeneğini açın, kamu malı beste havuzundan parçayı ve en fazla %40 olacak ses düzeyini seçip kaydedin. Varsayılan düzey %20'dir. Müzik yalnızca ders bitişi ile aynı gün içindeki sıradaki zil arasında çalar; sıradaki zilden bir saniye önce, bir tören/tatbikat başlatıldığında veya **Sesi durdur** düğmesine basıldığında kesilir.

## Zil ses düzeyi

Üst çubuktaki **Yönetim** düğmesinden **Okul ve cihaz ayarları** bölümünü açın. **Zil ses düzeyi** çubuğu öğrenci, öğretmen, teneffüs, tören ve tatbikat yayınlarının ortak seviyesini %0–100 arasında ayarlar. Teneffüs müziğinin ayrı ve düşük güvenlik sınırı değişmez. Ses düzeyini değiştirdikten sonra gerçek yayından önce **Sesler ve sirenler** sayfasında kısa bir deneme yapın.

## Sınav haftası

Ortak sınav ya da yazılı haftasında ders zili yerine sınav anonslarını çaldırmak için:

1. **Tatil ve törenler → Sınav planla** düğmesine basın.
2. Plana bir ad verin, ilk ve son sınav gününü gg.aa.yyyy biçiminde yazın ve sınavın yapılacağı hafta günlerini işaretleyin (varsayılan Pazartesi–Cuma; aralıktaki cumartesi/pazar işaretlenmedikçe etkilenmez).
3. Her sınav oturumunun başlangıç saatini ve süresini girin (ör. 09:00, 40 dk). Birden çok oturum için **Oturum ekle**; her gün aynı saatler kullanılır. Günden güne saatler değişiyorsa her gün için ayrı plan ekleyin.
4. **Hazırlık anonsu** kaç dakika önce çalsın, belirleyin (varsayılan 5; 0 yazarsanız hazırlık anonsu çalmaz).
5. **Sınav saatleri dışında ders zilleri çalmaya devam etsin** açıkken yalnız sınav penceresindeki (hazırlık anonsundan süre bitimine kadar) ders zilleri susar; kapatırsanız o günlerde haftalık ders zillerinin tümü susar.
6. Penceredeki **Önizleme** çalacak anonsları ve ilk sınav günü susacak zilleri gösterir. **Takvime ekle** ile kaydedin; planı tablodan çift tıklayarak yeniden düzenleyebilirsiniz.
7. Aynı güne iki ayrı sınav planı düşebilir (ör. ortak sınav ile okul sınavı); iki planın anonsları da çalar. Ancak saatleri, hazırlık anonsundan süre bitimine kadar birbirine değmemelidir; değerse **Sınav saatleri çakışıyor** uyarısı çıkar ve plan kaydedilmez.

Her oturumda üç anons çalar: hazırlık ("Sevgili öğrenciler, sınav birazdan başlayacaktır. Lütfen salondaki yerlerinizi alınız."), başlangıç ("Sınavınız başlamıştır. Hepinize başarılar dileriz.") ve süre bitti ("Sınav süresi sona ermiştir. Lütfen kalemlerinizi bırakınız."). Her anonstan önce kısa bir çan melodisi vardır. Anonslar anons ses çıkışından çalar; **Sesler ve sirenler → Sınav anonsları** grubundan dinlenebilir ve **Dosya seç** ile kendi kaydınızla değiştirilebilir. Sınav gününde planlanmış bir tören varsa tören de çalar.

## Tören veya kısaltılmış gün

Tören kuralları diğer kuralların **üzerine** biner: aynı güne birden çok tören ekleyebilirsiniz (ikili eğitimde sabah ve öğle İstiklâl Marşı gibi); tören, o günün geçerli programını (normal, kısaltılmış, sınav ya da telafi) silmez, yalnız aynı saatteki zilin yerine geçer. Tatil kuralı olan günde yalnız tören çalar. Gün içinde eklenen ya da adı değiştirilen kural, o gün çoktan çalmış zilleri yeniden çaldırmaz.

Hazır İstiklâl Marşı ve 10 Kasım akışları için **Tatil ve törenler → Tören planla** yeterlidir. Kısaltılmış gün ya da kendi olay listesi olan özel gün için:

1. **Tatil ve törenler → İstisna ekle** yolunu açın.
2. Türü ve tarihi seçin.
3. **Haftalık günü kopyala** ile normal günü başlangıç noktası yapın.
4. Gerekmeyen olayları silin; tören/anons satırlarını ekleyin ve oturumu seçin.
5. Kaydedip **Sistem kontrolü** sayfasını yenileyin. Tören dosyalarını en geç bir gün önce deneyin.

## Güncellemeler

Okul Zili haftada en çok bir kez, internet varsa, `okulapp.org`'dan yalnız en son sürümün numarasını okur; okul, kişi ya da bilgisayar bilgisi gönderilmez ve hiçbir şey kendiliğinden indirilip kurulmaz. Yeni sürüm yayımlandığında kenar çubuğunda **Yeni sürüm** düğmesi belirir. **Hakkında ve Lisans** sayfasındaki **Şimdi denetle** elle denetler, **İndirme sayfası** tarayıcıda okulapp.org'u açar. Kurulumu ders saati dışında yapın: kurucu çalışan uygulamayı kapatır, kurulum sonunda **Okul Zili'ni çalıştır** seçeneğiyle yeniden açılır; ayarlarınız ve sesleriniz korunur. Otomatik denetimi **Yönetim → Okul ve cihaz ayarları** bölümünden kapatabilirsiniz.

## Yerel panel

Yerel panel, tarayıcıda açılan küçük bir kontrol sayfasıdır: öğrenci/öğretmen/teneffüs/blok geçiş zili ve kayıtlı anonsu çalar, sesi durdurur, bugünü sessize alır (**Bugün zil çalma** ile aynı) ve sonraki zili 5 dakika erteler. Sayfada okul adı, zil bilgisayarının saati, sonraki zil ve o an çalan yayın görünür.

- Panel varsayılan olarak **kapalıdır**; kapalıyken uygulama hiçbir bağlantı kabul etmez.
- Açıldığında varsayılan olarak **yalnız zil bilgisayarının kendi tarayıcısından** açılır (`http://127.0.0.1:8765`). Okul ağındaki başka bir bilgisayardan kullanmak isterseniz aşağıdaki **Yerel ağ paneli** bölümündeki adımları izleyin; bu ayrı bir karardır ve ayrı bir onay ister.
- **Açmak için:** yönetici profiliyle **Yönetim → Yerel panel** bölümüne girin. Önce **Parola belirle** ile panel parolasını tanımlayın, sonra **Paneli aç**a basın. Panel açıkken üst çubukta **Yerel panel AÇIK** rozeti ve sayfaların üstünde panel şeridi durur; **Sistem kontrolü** sayfasında "Yerel panel" satırı adresi gösterir. Kapatmak için aynı pencerede ya da şeritteki **Paneli kapat**.
- **Parola kuralları:** en az 10 karakter; yalnız rakamlardan oluşamaz; en az dört farklı karakter içermelidir; yönetici/nöbetçi/görüntüleme PIN'leriyle aynı olamaz; kolay tahmin edilen parolalar (okul adı, "parola"/"password" gibi yaygın sözcükler ve bunların `p@ssw0rd` gibi rakam/simgeyle yazımı, `qwerty`, `1qaz2wsx` ya da `123456` gibi klavye ve sayı dizileri, yinelemeler, yalnız yıl eklenmiş sözcükler) kabul edilmez. Bu denetim her zayıf parolayı yakalayamaz; en güvenlisi **Öner** düğmesidir. Yerel PIN panelde kullanılmaz, panel parolası da uygulama girişinde geçmez. **Öner** düğmesi güçlü bir parola üretir ve yalnız o pencerede bir kez gösterir; not alın. Parola değişince açık panel oturumları kapanır. Parolayı tarayıcıya kaydetmeyin.
- **Panelden yapılamayanlar:** İstiklâl Marşı, saygı duruşu, sınav anonsları, tatbikat ve ikaz sesleri panelden çalınamaz; tören ya da ikaz yayını panelden durdurulamaz; **Zilleri duraklat** panelde yoktur. Bunlar için uygulama penceresini kullanın.
- **Zil çal düğmeleri ne zaman kapalıdır:** panelden zil çalma şu dört durumda reddedilir; sayfa düğmeleri soluk gösterir ve nedenini yazar: (1) **Bugün zil çalma** açıkken; (2) planlı bir sınav sürerken (hazırlık anonsundan "süre bitti" anonsuna kadar); (3) tören, tatbikat ya da planlı anons yayını çalarken; (4) okul saati dışında — bugünün ilk zilinden 60 dakika öncesi ile son zilinden 60 dakika sonrası arası "okul saati"dir, zil programı olmayan günde (hafta sonu, tatil) panelden zil çalınamaz. Sınavın "süre bitti" anonsu ertelenirse sınav, anons gerçekten çalana kadar sürüyor sayılır. Bu durumlarda da panelden durum görülebilir ve **Sesi durdur** kullanılabilir. **Bugün zil çalma**yı panelden **açabilirsiniz**; **kaldırmak** ise yalnız onu panelden açtıysanız mümkündür: zil bilgisayarından açılan sessize alma panelden kaldırılamaz (düğme soluk görünür ve nedenini yazar), zil bilgisayarından kaldırılır. Zil bilgisayarının kendi penceresi bu kısıtlardan etkilenmez: gerekirse zili oradan çalın.
- Panelde 15 dakika işlem yapılmazsa oturum kapanır; işiniz bitince **Çıkış**a basın. Art arda hatalı parola girilirse (beşinci hatadan sonra) her hatada bekleme süresi uzar: 2 saniyeden başlar, en çok 5 dakikaya çıkar; bekleme sırasında doğru parola da kabul edilmez. Bu bekleme adrese göredir: tek bir bilgisayardan yapılan hatalı denemeler başka bilgisayardaki kullanıcıyı bekletmez. Aynı adresten art arda sekizinci hatada uygulama penceresinde **kritik uyarı** çıkar (denemeler sürerse yinelenir). Bir adresten son 24 saatte 20 hatalı deneme birikirse (arada doğru giriş yapılmış olsa da) ayrı bir **kritik uyarı** çıkar ve o adresin her yeni hatalı denemesi yalnız o adresi 5 dakika kilitler. **Ağ kilidi** ise birden çok adrese dağılmış denemelere karşıdır ve iki durumda kurulur: (a) birden çok adresten bir dakika içinde 10'dan çok hatalı deneme gelirse; (b) son 24 saatte en az dört ayrı adresten toplam 20 hatalı deneme birikmişse — bu durumda, **henüz beş hata yapmamış herhangi bir adresin tek bir hatalı denemesi (masum bir yazım hatası da olsa)** kilidi yeniden kurar. Ağ kilidi, panele daha önce doğru parolayla girmemiş ağ adreslerinin tümünü 5 dakika kilitler; zil bilgisayarının kendisi ve son 24 saat içinde (uygulama yeniden başlatılmadan) doğru parolayla girmiş bilgisayarlar etkilenmez. Uygulama her yeniden başladığında "daha önce girmiş" bilgisayar listesi boşalır; yani (b) durumu sürerken sabah ilk girişi yapacak kişi de kilide takılabilir. Böyle bir durumda uygulama **kritik uyarı** verir; beklemeyi ve bütün kilitleri kaldırmak için yönetici profiliyle **Yönetim → Yerel panel → Giriş kilidini sıfırla**ya basın, denemeler sizden kaynaklanmıyorsa paneli kapatıp parolayı değiştirin. Ziller bunların hiçbirinden etkilenmez.
- Panelden yapılan her işlem olay günlüğüne "panel" etiketiyle yazılır ve **Olay günlüğü** sayfasında kimin, hangi adresten, neyi, hangi sonuçla yaptığı okunur (ör. `Eylem kaydı: panel (nöbetçi, 127.0.0.1): Zil çal — … — tamam`). Panel girişleri (başarılı ve hatalı) ve çıkışlar da aynı sayfada görünür. Sayfanın üstündeki arama kutusu ve **Tümü / Uyarılar / Kritik / Panel** seçimi listeyi daraltır; **Panel** panelle ilgili kayıtları (açma/kapama, ayar, parola, giriş ve kilit kayıtları; zil bilgisayarının penceresinden yapılmış olsalar da) ve panelden yapılan işlemleri gösterir; zil bilgisayarının penceresinden yapılan zil çalma, durdurma, duraklatma gibi işlemler burada görünmez. Aynı kayıtlar ayrı bir **denetim izi** dosyasında da tutulur (aşağıda).
- **Sesi durdur** düğmesi her basışta işlenir. Aynı zil ya da erteleme düğmesine 3 saniye içinde ikinci kez basılırsa ikinci istek yinelenmez (çift tıklama koruması).

Kapı numarası (varsayılan 8765) aynı pencereden değiştirilebilir. Panel ayarı, parolası ve denetim izi yedek dosyasına girmez.

## Yerel ağ paneli

Bu bölüm, paneli zil bilgisayarının dışındaki bir bilgisayardan (ör. müdür yardımcısı odası) kullanmak isteyenler içindir. Zorunlu değildir; yapmazsanız panel yalnız zil bilgisayarında kalır.

**Önce bilmeniz gerekenler:** bağlantı şifresizdir; yalnız okulun kendi ağından (10.x.x.x, 172.16–31.x.x, 192.168.x.x adresleri) gelen bağlantı kabul edilir ve bunu değiştiren bir ayar yoktur — yine de modemde port yönlendirme yapmayın: yönlendirme yapan bazı cihazlar internetten gelen bağlantıyı okul içinden geliyormuş gibi gösterir; telefon için ayrı bir tasarım, süreli (kendiliğinden kapanan) açma ve kişiye özel hesap yoktur — herkes aynı panel parolasını kullanır.

### Üç erişim kapsamı

| Seçenek | Kim ulaşır | Ne zaman seçilir |
|---|---|---|
| **Yalnız bu bilgisayar** (varsayılan) | Yalnız zil bilgisayarının kendi tarayıcısı | Paneli başka yerden kullanmayacaksanız. En güvenli seçenek. |
| **Yalnız listedeki adresler** | Adresini yazdığınız bilgisayarlar (ve zil bilgisayarı) | Panel belli bir-iki idari bilgisayardan kullanılacaksa. **Önerilen ağ seçeneği.** |
| **Yerel ağdaki tüm cihazlar** | Okul ağına bağlı her cihaz giriş sayfasını görür | Yalnız idari ağ öğrenci/misafir ağından ayrıysa düşünün. |

Adres sınırlaması isteğe bağlı bir ek engeldir; parolanın yerine geçmez. Her kapsamda panele girmek için panel parolası gerekir. Zil bilgisayarının kendisi her kapsamda izinlidir. **İzin listesi yalnız "Yalnız listedeki adresler" seçiliyken uygulanır:** "Yerel ağdaki tüm cihazlar" seçiliyken liste kutusu kapalıdır ve listede ne yazarsa yazsın okul ağındaki her cihaz giriş sayfasına ulaşır.

### Adım adım: paneli okul ağına açma

1. **Sabit adres verin.** Modemin/ağ cihazının yönetim sayfasından zil bilgisayarına ve paneli kullanacak bilgisayarlara sabit adres tanımlayın (DHCP rezervasyonu). Adres değişirse hem yer imi hem izin listesi bozulur. (Okul ağını siz yönetmiyorsanız bu adımı ağ sorumlusundan isteyin.)
2. Zil bilgisayarında yönetici profiliyle **Yönetim → Yerel panel** bölümünü açın. Panel parolası tanımlı değilse pencerenin üstünde "önce panel parolası belirleyin" uyarısı görünür ve **Paneli aç** düğmesi çalışmaz: pencereyi aşağı kaydırıp **Panel parolası** satırındaki **Parola belirle** ile tanımlayın.
3. **Panele kimler ulaşabilir?** kartında kapsamı seçin.
4. **Bu bilgisayarın ağ adresi** listesinden zil bilgisayarının okul ağındaki adresini seçin (ör. `192.168.1.10`). Tek adres varsa kendiliğinden seçilidir. Liste boşsa ağ kablosunu ya da Wi-Fi bağlantısını denetleyip **Yenile**ye basın. Panel ağda yalnız bu tek adreste dinler.
5. **Yalnız listedeki adresler**i seçtiyseniz **İzin listesi** kutusuna her satıra bir adres yazın (örnekler aşağıda). Hatalı satır varsa pencere "Satır 2: …" biçiminde hangi satırın neden kabul edilmediğini söyler. Tek bilgisayar için adresi eğik çizgisiz yazın (`192.168.1.25`); `192.168.1.25/24` gibi karışık yazım kabul edilmez, çünkü bu tek bilgisayarı değil 256 adresi kapsar.
6. **Erişim ayarını kaydet**e basın. **Paneli okul ağına açmadan önce okuyun** penceresi açılır; dokuz maddeyi okuyun, alttaki onay kutusunu işaretleyin ve **Ağa aç**a basın. Kutuyu işaretlemeden düğme çalışmaz; vazgeçerseniz hiçbir ayar değişmez. Onayınızın tarihi kaydedilir ve pencerede "Risk bilgilendirmesi … tarihinde onaylandı" diye görünür.
7. Panel kapalıysa **Paneli aç**a basın. Windows'ta bu aşamada panel henüz yalnız bu bilgisayardan açıktır; durum satırı "ağ paneli güvenlik duvarı kuralını bekliyor" yazar.
8. **Güvenlik duvarı kuralını kurun** (ayrıntı aşağıdaki bölümde). Windows'ta uygulama kuralı kurmayı kendisi önerir; **Evet** deyin ve Windows'un "Bu uygulamanın cihazınızda değişiklik yapmasına izin veriyor musunuz?" penceresinde de **Evet**i seçin. **Ağ paneli ancak kural kurulduktan sonra açılır;** kural kurulunca birkaç saniye içinde kendiliğinden açılır. (Windows ayrıca "Windows Güvenlik Duvarı bu uygulamanın bazı özelliklerini engelledi" diye bir pencere gösterirse **İptal**e basın; ancak İptal de program için bir **engelleme kuralı** yazar ve o kural silinene kadar ağ paneli başka bilgisayarlardan açılmaz. Silme adımları SORUN-GIDERME.md'deki "Windows'un kendi kuralları" maddesindedir — ayrıntı aşağıda.)
9. Üst çubuktaki rozet artık kırmızı zeminde **Ağ paneli AÇIK · adres:kapı** yazar. Şeritteki ya da penceredeki **Adresi kopyala / Kopyala** ile adresi alın.
10. **Deneyin:** izin verdiğiniz bilgisayarın tarayıcısına adresi yazın (ör. `http://192.168.1.10:8765`); giriş sayfası açılmalıdır. Ardından **öğrenci/misafir Wi-Fi'ına bağlı bir cihazdan** aynı adresi deneyin; sayfa **açılmamalıdır**. Açılıyorsa kapsamı **Yalnız listedeki adresler** yapın.

### İzin listesi örnekleri

| Yazdığınız satır | Anlamı |
|---|---|
| `192.168.1.25` | Yalnız bu tek bilgisayar |
| `192.168.1.25` ve alt satıra `192.168.1.26` | İki bilgisayar |
| `192.168.1.0/24` | 192.168.1.0 – 192.168.1.255 arasındaki bütün cihazlar |
| `10.20.30.0/28` | 10.20.30.0 – 10.20.30.15 arasındaki 16 adres |

- En çok 64 satır yazılabilir. Aynı satırı iki kez yazarsanız biri atılır.
- Yalnız okul içi adresler yazılabilir: `10.x.x.x`, `172.16.x.x`–`172.31.x.x`, `192.168.x.x`. İnternet adresleri hiçbir ayarla kabul edilmez.
- `169.254.x.x` (bilgisayar ağdan adres alamadığında kendiliğinden oluşan adres) ve `127.x.x.x` (bu bilgisayarın kendisi) listeye yazılamaz; zil bilgisayarı zaten her zaman izinlidir.
- **Yalnız listedeki adresler** seçiliyken liste boş bırakılamaz.
- Listeden bir adresi çıkardığınızda o bilgisayardaki açık panel oturumu hemen kapanır.

### Risk bilgilendirmesi (dokuz madde)

Aşağıdaki metin, paneli ağa açarken pencerede gösterilen ve onayladığınız metnin aynısıdır (metin sürümü 1). Onayladıktan sonra da **Yönetim → Yerel panel → Bilgilendirmeyi oku** ile yeniden okuyabilirsiniz. Metin bir sürüm güncellemesiyle değişirse eski onayınız geçersiz sayılır: panel kendiliğinden yalnız bu bilgisayara döner ve ağa açmak için yeni metni yeniden onaylamanız istenir.

**Paneli okul ağına açmadan önce okuyun**

1. Bu özellik zil bilgisayarını okul ağındaki başka cihazlara açar. Kapalıyken uygulama hiçbir bağlantı kabul etmez.
2. Bağlantı şifresizdir: aynı ağdaki teknik bilgisi olan biri panel parolasını görebilir. Panel parolasını başka hiçbir yerde kullanmayın.
3. Akıllı tahtalar ya da öğrenci/misafir Wi-Fi'ı aynı ağdaysa panel onlara da görünür. Adres sınırlaması kullanın ve öğrenci ağındaki bir cihazdan sayfanın açılmadığını deneyin.
4. Adres sınırlaması ek bir engeldir, kimlik doğrulama değildir; adres taklit edilebilir. Asıl koruma panel parolasıdır.
5. Zil bilgisayarına ve izin verdiğiniz bilgisayarlara sabit adres verin (modemde DHCP rezervasyonu). Adres değişirse hem yer imi hem izin listesi bozulur.
6. Modemde port yönlendirme yapmayın. Uygulama internet adreslerinden gelen bağlantıyı reddeder; ama yönlendirme yapan bazı cihazlar bağlantıyı okul içinden geliyormuş gibi gösterir ve panel o zaman internete açılmış olur.
7. Anonsta bir öğrencinin adını bir olayla birlikte anmayın; anons bütün okula yayınlanır.
8. Panel parolasını tarayıcıya kaydetmeyin. Ortak bilgisayarda işiniz bitince çıkış yapın; görev değişikliğinde parolayı değiştirin.
9. Kullanmadığınız dönemde paneli kapatın ve uygulama güncellemelerini izleyin.

### Güvenlik duvarı

**Windows.** Windows, başka bilgisayardan gelen bağlantıyı güvenlik duvarında durdurur; panelin ağdan açılması için tek bir izin kuralı gerekir. Kuralı Okul Zili yazar ve siler; siz yalnız onay verirsiniz.

- **Yönetim → Yerel panel → Güvenlik duvarı** kartı kuralın durumunu gösterir. **Kuralı kur** (kural başka kapı için yazılmışsa **Kuralı güncelle**) düğmesine basın; Windows "Bu uygulamanın cihazınızda değişiklik yapmasına izin veriyor musunuz?" diye sorar, **Evet**i seçin (bilgisayarın yönetici parolası istenebilir). Durum birkaç saniye içinde yenilenir; "İşlem tamamlanmadı" yazarsa izin verilmemiştir, **Yeniden denetle**ye basın ya da işlemi yineleyin.
- Kural bilinçli olarak dardır: adı **Okul Zili Yerel Ag Paneli**; yalnız **Özel** ve **Etki alanı** ağ profilinde, yalnız zil bilgisayarının kendi alt ağından, yalnız panelin kapısına ve yalnız Okul Zili programına izin verir. **Ortak** ağ profilinde kural hiç uygulanmaz; bu yüzden zil bilgisayarının seçili adresi Windows'ta **Ortak** ağ olarak tanımlıysa ağ paneli açılmaz ve durum satırı ile Güvenlik duvarı kartı bunu söyler (Windows yeni bağlanılan ağları çoğu zaman Ortak sayar). Ağ okulun kendi iç ağıysa profili **Özel** yapın (SORUN-GIDERME.md, "Panel başka bilgisayardan açılmıyor", 4. madde); profil değişince ağ paneli birkaç dakika içinde kendiliğinden açılır (beklemeden: kartta **Yeniden denetle**). Profil okunamazsa panel açılır ama kart uyarı gösterir.
- **Ağ paneli kural olmadan açılmaz.** Kural yokken, başka kapı için yazılmışken, Windows Güvenlik Duvarı ekranından devre dışı bırakılmış ya da "engelle"ye çevrilmişken panel yalnız bu bilgisayardan kullanılır; kural kurulunca/güncellenince ağ paneli kendiliğinden açılır. Bunun nedeni şudur: kuralsız bir program ağda dinlemeye başlarsa Windows kendi **"Windows Güvenlik Duvarı bu uygulamanın bazı özelliklerini engelledi"** penceresini gösterir. O pencerede **Erişime izin ver** denirse Windows programa bütün kapılar için (işaretliyse Ortak ağlarda da) geniş bir izin yazar; **İptal** denirse program için bir **engelleme** kuralı yazar ve engelleme izinden üstün olduğu için panel ağdan hiç açılmaz. Okul Zili bu pencerenin çıkmaması için ağda dinlemeye kuraldan sonra başlar ve ağ profili Ortak iken ağda hiç dinlemez. Pencere yine de çıkarsa **İptal**e basın (iki seçenekten dar olanı budur), ama hangi düğmeye basılırsa basılsın Windows program için kendi kuralını yazar: İptal bir **engelleme kuralı** yazar ve Güvenlik duvarı kartı "uygun" dese de panel ağdan açılmaz. O kuralı bilgisayarın yöneticisi SORUN-GIDERME.md'deki "Windows'un kendi kuralları" maddesine göre siler.
- Kapı numarasını değiştirirseniz kural eski kapıda kalır: ağ paneli kapanır, pencere kuralı güncellemeyi önerir ve **Kuralı güncelle** ile izin verdiğinizde ağ paneli yeni kapıda açılır (kural kendiliğinden değişmez, çünkü Windows yönetici izni ister).
- Paneli ağdan kapattığınızda (kapsamı **Yalnız bu bilgisayar** yaptığınızda ya da paneli kapattığınızda) uygulama kuralı kaldırmayı önerir: **Kuralı kaldır**. Okul Zili'ni bilgisayardan kaldırırsanız kaldırıcı da kuralı siler.
- **Sistem kontrolü** sayfasındaki **Panel güvenlik duvarı** satırı şu durumları uyarı olarak gösterir: panel okul ağına açılacak şekilde ayarlı ama kural yok (ağ paneli açılmaz); kural var ama başka kapı için yazılmış, devre dışı ya da engelleyen bir kural; kural duruyor ama panel okul ağına açık değil.

**Pardus / Linux.** Okul Zili bu sistemlerde güvenlik duvarına dokunmaz. **Güvenlik duvarı** kartındaki **Yönergeyi göster** düğmesi, bilgisayarın yöneticisinin Uçbirim'de bir kez çalıştıracağı komutu sizin adresinize ve kapınıza göre yazılmış olarak gösterir. Örnek (ağınız `192.168.1.0/24`, kapı 8765 ise):

```bash
sudo ufw allow from 192.168.1.0/24 to any port 8765 proto tcp comment 'Okul Zili paneli'
```

Paneli ağa kapattığınızda aynı kuralı kaldırın:

```bash
sudo ufw delete allow from 192.168.1.0/24 to any port 8765 proto tcp
```

Güvenlik duvarının açık olup olmadığını `sudo ufw status` gösterir; kapalıysa kural gerekmez.

### İdari bilgisayardan bağlanma

1. Tarayıcının adres çubuğuna zil bilgisayarındaki rozette/şeritte yazan adresi **başında `http://` ile** yazın (ör. `http://192.168.1.10:8765`). `https://` ile açılmaz.
2. Panel parolasını girin. Tarayıcı "parolayı kaydedeyim mi?" diye sorarsa **Hayır** deyin.
3. Adresi yer imlerine ekleyebilirsiniz.
4. İşiniz bitince **Çıkış**a basın; 15 dakika işlem yapılmazsa oturum kendiliğinden kapanır.

Sayfanın altında panelin kapsamı yazar ("okul ağındaki cihazlardan erişilir; bağlantı şifresizdir." gibi).

### Zil bilgisayarında neler görünür

- Üst çubukta kalıcı rozet: ağa açıkken kırmızı **Ağ paneli AÇIK · adres:kapı**, yalnız bu bilgisayardayken **Yerel panel AÇIK · kapı N**.
- Sayfaların üstündeki panel şeridi: panel adresi ve **Adresi kopyala**; altında **son uzak eylem** satırı (ne yapıldı ve sonucu, kim, hangi adresten, ne zaman); **Oturumları kapat** (panel açık kalır, herkes yeniden parola girer) ve tek tıkla **Paneli kapat**. Son iki düğme yönetici profili ister.
- Zil bilgisayarı dışındaki bir adresten **ilk girişte** pencerede uyarı ve tepsi bildirimi çıkar ("Panele ağdaki bir cihazdan giriş yapıldı: … "); aynı anda birkaç bilgisayar ilk kez girerse her biri ayrı bildirilir. Giriş bilginiz dışındaysa paneli kapatın ve parolayı değiştirin.
- Seçili ağ adresi bilgisayarda bulunamazsa (kablo çıkmış, Wi-Fi kopmuş, adres değişmiş) **kritik uyarı** çıkar: panel yalnız bu bilgisayardan açılmaya devam eder, adres geri gelince ağ paneli kendiliğinden yeniden açılır (yarım dakikada bir denenir; beklemeden denemek için **Ağı yeniden dene**).

### Parolayı değiştirme

**Yönetim → Yerel panel → Parolayı değiştir.** Eski parola sorulmaz; yönetici PIN'i yeterlidir. Parola değişince bütün panel oturumları kapanır ve herkes yeni parolayla girer. Görev değişikliğinde (paneli kullanan kişi değiştiğinde) ve parolanın başkasınca öğrenildiğinden şüphelendiğinizde parolayı değiştirin.

### Paneli ağdan kapatma

- **Hemen kapatmak:** şeritteki **Paneli kapat** (panel tümüyle kapanır; uygulama hiçbir bağlantı kabul etmez).
- **Yalnız ağ erişimini kapatmak:** **Yönetim → Yerel panel**de kapsamı **Yalnız bu bilgisayar** yapıp **Erişim ayarını kaydet**e basın. Ağdaki oturumlar hemen kapanır.
- Ardından güvenlik duvarı kuralını kaldırın (uygulama önerir).
- Uzun tatillerde ve paneli kullanmadığınız dönemlerde kapalı tutun.

### Denetim izi

Panel girişleri, çıkışlar, panelden yapılan eylemler, reddedilen istekler, panel ayar değişiklikleri ve risk bilgilendirmesi onayı olay günlüğüne ek olarak veri dizininde ayrıca tutulur. Bu dosyalara parola ya da serbest metin hiçbir zaman yazılmaz.

- **İki ayrı dosya vardır.** `denetim-izi.jsonl` yalnız parolayı bilen ya da zil bilgisayarının başındaki kişinin yaptıklarını tutar: başarılı girişler, çıkışlar, eylemler, ayar değişiklikleri (hangi kapsam, hangi ağ adresi, izin listesinde kaç satır), risk onayı. `denetim-izi.jsonl.ret` ise parola bilmeden üretilebilen kayıtları tutar: reddedilen bağlantılar (hangi adresten geldiği ve nedeniyle birlikte), reddedilen istekler, hatalı ve kilide takılan girişler. Böylece ağdaki bir cihazın çok sayıda reddedilen isteği "kim, ne yaptı" kayıtlarını dosyadan düşüremez.
- Dosyaların boyutu sınırlıdır (birincisi en çok yaklaşık 3 MB, ikincisi 1 MB); dolunca en eski kayıtlar silinir. Olağan kullanımda bu aylar sürer; ne kadar geriye bakılabileceği kullanım yoğunluğuna bağlıdır, sabit bir süre garanti edilmez.
- Aynı kayıt bir saat içinde en çok 12 kez yazılır; fazlası sayılır ve saat dolunca "aynı kayıt şu kadar kez daha yinelendi" diye tek satır olarak eklenir.
- Yönetici profiliyle **Yönetim → Denetim izini dışa aktar** iki dosyadaki **bütün** kayıtları zaman sırasıyla birleştirip (ret dosyasındaki kayıtlar ana dosyanın kayıtlarını dışa aktarımdan düşürmez; ne kadar geriye gidildiği yalnız dosya boyutu sınırına bağlıdır) Excel'de açılan bir tablo (CSV) ya da düz metin olarak kaydeder. Dışa aktarılan dosyada olay, eylem ve sonuç **Türkçe** yazılır (ör. "Zil çal", "reddedildi: okul saati dışı") ve adreslerin son bölümü gizlenir (ör. `192.168.1.x`). Gizlenmemiş adres gerekiyorsa (ör. reddedilen bir bilgisayarın yeni adresini öğrenmek için) **Olay günlüğü** sayfasına bakın.
- Denetim izi yedek dosyasına girmez.

### Yazdırılabilir tek sayfa — panel kullanım yönergesi

Bu sayfayı yazdırıp boşlukları doldurarak paneli kullanan bilgisayarın yanına asabilirsiniz. **Panel parolasını bu kâğıda yazmayın.**

---

**OKUL ZİLİ — PANEL KULLANIM YÖNERGESİ**

Panel adresi: `http://____.____.____.____:________`  (başında `http://` olmalı)

**Giriş**

1. Tarayıcıda yukarıdaki adresi açın, panel parolasını girin.
2. Tarayıcı parolayı kaydetmeyi önerirse **Hayır** deyin.

**Yapabilecekleriniz**

- **Zil çal:** öğrenci, öğretmen, teneffüs, blok geçiş zili ya da kayıtlı anons.
- **Sesi durdur:** çalan olağan zili keser.
- **Bugünü sessize al / Sessize almayı kaldır:** günün kalan zillerini susturur ya da yeniden açar; yalnız o an işe yarayan düğme görünür. **Sessize almayı kaldır** yalnız sessize almayı panelden açtıysanız çalışır; zil bilgisayarından açıldıysa oradan kaldırılır.
- **Sonraki zili 5 dk ertele.**

**Yapamayacaklarınız (zil bilgisayarından yapılır)**

- İstiklâl Marşı, saygı duruşu, sınav anonsu, tatbikat ve ikaz sesleri panelden çalınmaz.
- Tören ya da ikaz yayını panelden durdurulmaz.
- Zilleri duraklatma panelde yoktur.

**Zil düğmeleri soluksa** nedeni sayfada yazar: bugün zil çalma açıktır, sınav sürüyordur, tören/tatbikat/anons çalıyordur ya da okul saati dışındadır.

**Kurallar**

1. İşiniz bitince **Çıkış**a basın.
2. Parolayı kimseyle paylaşmayın, kâğıda ya da tarayıcıya kaydetmeyin, başka yerde kullanmayın.
3. Zil çalmadan önce sayfadaki **Şu anda çalan** satırına bakın; başka bir yayın sürüyorsa bekleyin.
4. Sayfa açılmıyorsa ya da "Zil bilgisayarına ulaşılamıyor" yazıyorsa zil bilgisayarının başına gidin; zil oradan her zaman çalınabilir.
5. Parolanın başkasınca öğrenildiğinden şüphelenirseniz hemen sorumluya bildirin.

Sorumlu (görev): ______________________   Dâhili telefon: __________

---

## Yedek alma ve başka bilgisayara taşıma

Yönetici profiliyle üst çubuktaki **Yönetim → Yedekleme ve geri yükleme** bölümünü kullanın. `.okulzili` dosyası programı ve kullanılan sesleri içerir; PIN, günlükler, yerel panel ayarı/parolası ve denetim izini içermez. Geri yüklemede yedekte ses dosyası (`sesler/*.wav`) dışında bir dosya bulunursa yedek hiç uygulanmaz. Geri yüklemeden önce seçtiğiniz dosyanın doğru okula ait olduğunu doğrulayın.

## Gün sonu

- Ertesi gün için **Sistem kontrolü** sayfasına bakın; özellikle yarınki tören satırını inceleyin.
- Bilgisayarı kapatmak yerine okul politikasındaki yöntemi izleyin. Elektrik kesintisi sonrası otomatik açılış yapılandırılmış olmalıdır.
- Uygulamayı tamamen kapatırsanız zil çalmaz. Tam kapatma için tepsi menüsündeki **Uygulamayı kapat** komutunu kullanın ve onaylayın; Pardus/Linux'ta pencerenin kapatma düğmesindeki soruya **Hayır** demek de aynı işi görür.

## Acil durumda

Uygulamada ses yoksa amplifikatörün fiziksel mikrofon/anons yöntemini kullanın. “Ses gelmiyor” adımları için `SORUN-GIDERME.md` belgesine bakın. Sistem hiçbir ses cihazı görmüyorsa yazılımdaki yedek bip de hoparlörden çıkamaz; kırmızı görsel alarm bu fiziksel durumu bildirir.
