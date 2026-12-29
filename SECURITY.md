# Güvenlik Politikası

## Açık bildirme

Okul Zili için güvenlik açığı bildirimlerini herkese açık GitHub Issues yerine `aalidemirci@gmail.com` adresine gönderin.

Bildirimde gerçek okul adı, kurum içi zil çizelgesi, kullanıcı PIN'i, panel parolası, panel ayar dosyası (`uzak-erisim.json`), gerçek ağ adresi, günlük, denetim izi, yedek, ses/anons dosyası veya ekran görüntüsü paylaşmayın. Sorunu kişisel ve kurumsal veri içermeyen yeniden üretim adımlarıyla açıklayın.

## Ağ yüzeyi ve tehdit modeli özeti

Okul Zili çevrimdışı çalışır; bulut, hesap ve telemetri yoktur. Ağla ilgili her davranış [MIMARI.md](MIMARI.md) "Ağ kullanımı" bölümünde beyan edilir ve otomatik testle sınırlanır.

- **Giden bağlantılar** üç tanedir ve hiçbiri kimlik göndermez: yöneticinin elle başlattığı MEB ses indirmesi (bu sürümde indirme adresi tanımlı ses yoktur, bu yol kullanılmaz), varsayılan kapalı saat karşılaştırması ve haftalık sürüm numarası denetimi (kapatılabilir).
- **Gelen bağlantı** yalnız isteğe bağlı **yerel paneldir** (tarayıcıdan zil çalma, sesi durdurma, günü sessize alma, erteleme). Panel **varsayılan olarak kapalıdır**; kapalıyken uygulama hiçbir kapıyı dinlemez. Yalnız zil bilgisayarındaki yerel yönetici açabilir.
- Panel açıldığında varsayılan olarak **yalnız aynı bilgisayardan** (`127.0.0.1`) erişilir. Okul ağına açmak ayrı bir karardır: yönetici dokuz maddelik risk bilgilendirmesini onaylar, bilgisayarın tek bir IPv4 adresini seçer ve isterse adres izin listesi tanımlar. Uygulama hiçbir durumda bütün arayüzleri (`0.0.0.0`) dinlemez, IPv6 dinlemez ve özel ağ dışındaki (internet) adreslerden gelen bağlantıyı kapsam ne olursa olsun reddeder. Bu denetim yalnız bağlantının karşı adresine bakar: modemde port yönlendirme yapılırsa ve cihaz kaynak adresini kendi iç adresine çevirirse bağlantı okul içinden gelmiş görünür; port yönlendirme yapılmamalıdır.
- Panelin, yerel PIN'lerden ayrı bir parolası vardır; hatalı denemeler adres başına ve ağ genelinde sınırlanır ve yerel pencerede uyarı üretir. Tören, tatbikat ve ikaz sesleri panelden çalınamaz ve durdurulamaz.
- Windows'ta güvenlik duvarı kuralını uygulama yalnız yöneticinin onayıyla (UAC) yazar: yalnız Özel/Etki alanı profili, yalnız yerel alt ağ, yalnız panelin kapısı. Ağ dinleyicisi bu kural kurulmadan açılmaz (Windows'un kendi izin penceresinin yazacağı geniş ya da engelleyen kurallar oluşmasın). Linux'ta güvenlik duvarına dokunulmaz.
- Panel girişleri ve eylemleri yerel bir denetim izinde tutulur; parola ve serbest metin yazılmaz.

**Bilinen ve kabul edilmiş sınırlar** (açık olarak bildirmeniz gerekmez): panel bağlantısı şifresizdir (TLS yok), bu yüzden aynı ağ bölümünü dinleyebilen biri panel parolasını görebilir; adres izin listesi kimlik doğrulama değildir (adres taklit edilebilir); tek ortak panel parolası vardır; panel girişi ve bağlantı yuvaları hizmet reddine açıktır (zil zamanlayıcısı bundan etkilenmez); bilgisayarın kendi kullanıcısına karşı PIN ve panel parolası güvenlik sınırı değil caydırıcılıktır. Ayrıntı: MIMARI.md "Bilinen sınırlar".

**Özellikle bildirilmesini istediklerimiz:** panelin kapalıyken ya da "yalnız bu bilgisayar" kapsamındayken ağdan erişilebilmesi; özel ağ dışı bir adresin kabul edilmesi; parola olmadan eylem yapılabilmesi; tören/tatbikat sesinin panelden çalınabilmesi ya da korunan yayının durdurulabilmesi; panel üzerinden zil zamanlayıcısının durdurulabilmesi; denetim izine ya da günlüğe parola yazılması; yedek dosyasıyla panel ayarının değiştirilebilmesi.

## Desteklenen sürüm

Desteklenen sürüm en son yayımlanan kararlı sürümdür. Güvenlik düzeltmeleri doğrulandıktan sonra yeni bir GitHub Release olarak yayımlanır.
