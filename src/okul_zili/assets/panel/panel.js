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

  function el(kimlik) {
    return document.getElementById(kimlik);
  }

  function yaz(kimlik, metin) {
    var dugum = el(kimlik);
    if (dugum && typeof metin === "string" && dugum.textContent !== metin) {
      dugum.textContent = metin;
    }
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
    document.body.className = varMi ? "" : "kopuk";
  }

  function uygula(gorunum) {
    var i, dugum, oge;
    if (!gorunum || typeof gorunum !== "object") {
      return;
    }
    yaz("saat", gorunum.saat);
    yaz("sonraki", gorunum.sonraki);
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

    /* “Bugün zil çalma”yı zil bilgisayarı açtıysa KALDIR düğmesi devre dışıdır. */
    if (gorunum.sustur && typeof gorunum.sustur === "object") {
      var kaldirilabilir = gorunum.sustur.kaldirilabilir !== false;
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
    if (dugum && gorunum.rozetler instanceof Array) {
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
    if (dugum && gorunum.bildirimler instanceof Array) {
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
  }
})();
