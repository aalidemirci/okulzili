/* Okul Zili yerel paneli: durum satırlarını birkaç saniyede bir yeniler.
   Sayfa bu betik olmadan da çalışır (düz HTML formları). Betik yalnız aynı
   kaynaktaki /durum.json adresini okur; dış adrese istek göndermez ve metni
   yalnız textContent ile yazar. */
(function () {
  "use strict";

  var ARALIK_MS = 3000;
  var ZAMAN_ASIMI_MS = 2500;
  var ROZET_TURLERI = { tamam: true, uyari: true };
  var ardisikHata = 0;
  var sonListeler = {};

  function el(kimlik) {
    return document.getElementById(kimlik);
  }

  function yaz(kimlik, metin) {
    var dugum = el(kimlik);
    if (dugum && typeof metin === "string" && dugum.textContent !== metin) {
      dugum.textContent = metin;
    }
  }

  /* Değişmeyen liste yeniden çizilmez: ekran okuyucu her yoklamada yinelemesin,
     seçili metin kaybolmasın. */
  function degisti(ad, deger) {
    var metin = JSON.stringify(deger);
    if (sonListeler[ad] === metin) {
      return false;
    }
    sonListeler[ad] = metin;
    return true;
  }

  function bosalt(dugum) {
    while (dugum.firstChild) {
      dugum.removeChild(dugum.firstChild);
    }
  }

  function baglantiVar(varMi) {
    var uyari = el("baglanti");
    if (uyari) {
      uyari.hidden = varMi;
    }
    if (document.body.className === (varMi ? "" : "kopuk")) {
      return;
    }
    document.body.className = varMi ? "" : "kopuk";
    /* Bağlantı yokken basılan düğme tarayıcının hata sayfasını açar. "Sesi
       durdur" ve "Çıkış" yine de denenebilir kalır. */
    var dugmeler = document.getElementsByTagName("button");
    for (var i = 0; i < dugmeler.length; i += 1) {
      if (!dugmeler[i].hasAttribute("data-acik")) {
        dugmeler[i].disabled = !varMi;
      }
    }
  }

  function uygula(gorunum) {
    var i, dugum, oge;
    if (!gorunum || typeof gorunum !== "object") {
      return;
    }
    yaz("saat", gorunum.saat);
    if (gorunum.sonraki && typeof gorunum.sonraki === "object") {
      yaz("sonraki-saat", gorunum.sonraki.saat);
      yaz("sonraki-ad", gorunum.sonraki.ad);
      yaz("sonraki-sure", gorunum.sonraki.sure);
    }
    yaz("calan", gorunum.calan);
    yaz("erteleme", gorunum.erteleme);

    /* Yayın kapısı: zil düğmeleri kapalıyken devre dışı ve gerekçeli görünür.
       Asıl denetim sunucudadır; burası yalnız görünümü eşitler. */
    if (gorunum.zil && typeof gorunum.zil === "object") {
      var izinli = gorunum.zil.izinli !== false;
      var neden = el("zil-neden");
      var kutu = el("zil-dugmeleri");
      if (neden) {
        yaz("zil-neden", typeof gorunum.zil.neden === "string" ? gorunum.zil.neden : "");
        neden.hidden = izinli;
      }
      if (kutu) {
        var dugmeler = kutu.getElementsByTagName("button");
        for (i = 0; i < dugmeler.length; i += 1) {
          dugmeler[i].disabled = !izinli;
        }
      }
    }

    /* Yalnız o an işe yarayan sessize alma düğmesi görünür; sessize almayı zil
       bilgisayarı açtıysa kaldırma düğmesi devre dışıdır. */
    if (gorunum.sustur && typeof gorunum.sustur === "object") {
      var kaldirilabilir = gorunum.sustur.kaldirilabilir !== false;
      var sessizde = gorunum.sustur.acik === true;
      if (el("form-sustur") && el("form-kaldir")) {
        el("form-sustur").hidden = sessizde;
        el("form-kaldir").hidden = !sessizde;
      }
      var susturNeden = el("sustur-neden");
      var kaldir = el("sustur-kaldir");
      if (susturNeden) {
        yaz("sustur-neden", typeof gorunum.sustur.neden === "string" ? gorunum.sustur.neden : "");
        susturNeden.hidden = kaldirilabilir;
      }
      if (kaldir) {
        kaldir.disabled = !kaldirilabilir;
      }
    }

    dugum = el("rozetler");
    if (dugum && gorunum.rozetler instanceof Array && degisti("rozetler", gorunum.rozetler)) {
      bosalt(dugum);
      for (i = 0; i < gorunum.rozetler.length; i += 1) {
        oge = document.createElement("span");
        oge.className =
          "rozet rozet-" +
          (ROZET_TURLERI[gorunum.rozetler[i].tur] === true ? gorunum.rozetler[i].tur : "uyari");
        oge.textContent = String(gorunum.rozetler[i].metin);
        dugum.appendChild(oge);
      }
    }

    dugum = el("bildirimler");
    if (dugum && gorunum.bildirimler instanceof Array && degisti("bildirimler", gorunum.bildirimler)) {
      bosalt(dugum);
      for (i = 0; i < gorunum.bildirimler.length; i += 1) {
        oge = document.createElement("li");
        oge.textContent = String(gorunum.bildirimler[i]);
        dugum.appendChild(oge);
      }
      if (gorunum.bildirimler.length === 0) {
        oge = document.createElement("li");
        oge.textContent = "Bildirim yok.";
        dugum.appendChild(oge);
      }
    }
  }

  function basarisiz() {
    ardisikHata += 1;
    if (ardisikHata >= 2) {
      baglantiVar(false);
    }
  }

  function yokla() {
    var istek = new XMLHttpRequest();
    istek.open("GET", "/durum.json", true);
    istek.timeout = ZAMAN_ASIMI_MS;
    istek.onload = function () {
      var veri;
      if (istek.status === 200) {
        try {
          veri = JSON.parse(istek.responseText);
        } catch (hata) {
          basarisiz();
          return;
        }
        ardisikHata = 0;
        baglantiVar(true);
        uygula(veri.gorunum);
      } else if (istek.status === 401) {
        window.location.href = "/giris?m=oturum";
      } else {
        basarisiz();
      }
    };
    istek.onerror = basarisiz;
    istek.ontimeout = basarisiz;
    istek.send();
  }

  if (el("saat")) {
    window.setInterval(yokla, ARALIK_MS);
    /* Telefon kilidi açılınca eski bilgi beklemeden yenilenir. */
    document.addEventListener("visibilitychange", function () {
      if (!document.hidden) {
        yokla();
      }
    });
  }
})();
