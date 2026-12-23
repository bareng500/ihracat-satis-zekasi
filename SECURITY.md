# Güvenlik

## Güvenlik açığı bildirimi

Bulduğunuz açığı herkese açık bir issue olarak paylaşmayın. Depo sayfasındaki **Security** sekmesinde
**Report a vulnerability** seçeneği görünüyorsa bildirimi oradan yapın. Görünmüyorsa ayrıntı vermeden bir issue
açıp özel bir iletişim kanalı isteyin.

Bildirimde etkilenen sürümü, yeniden üretme adımlarını ve beklenen etkiyi belirtin. Gerçek şirket verisi, müşteri
bilgisi, token veya API anahtarı eklemeyin; sorunu `export-intel sample-data` ile üretilen veriyle gösterin.

Düzeltmeler yalnızca `main` dalındaki son sürüme yapılır.

## Hangi veri nereye gider?

| Veri | Nerede kalır / nereye gider |
|---|---|
| Veri dosyaları (`data/`) | Yalnızca yerelde okunur; depoya eklenmez. |
| MCP araç sonuçları | Ajanlar çalışırken Claude API'sine gönderilir (gizlilik ayarları uygulandıktan sonra). |
| Raporlar (`reports/`) | Yerelde saklanır. `reports` MCP sunucusu üzerinden sonraki çalıştırmalarda Claude API'sine gönderilebilir. |
| `kpi`, `validate-data`, `pseudonyms`, `security-check` çıktıları | Yalnızca yerelde; Claude API'sine istek yapılmaz. |

## Alınan önlemler

- **Ağ:** HTTP ile yayınlanan MCP sunucuları ağa açık adreslerde token ister; istemci uzak sunuculara şifresiz HTTP
  ile bağlanmaz.
- **Gizli bilgiler:** Token'lar yapılandırmaya veya komut satırına yazılmaz, dosyadan okunur. Hata mesajları ve
  `security-check` çıktısı gizli değerleri içermez.
- **Yapılandırma:** Tanınmayan ayarlar hata verir. Yanlış yazılmış bir gizlilik ayarı (ör. `pseudonimize_customers`)
  sessizce yok sayılıp kişisel verilerin gönderilmesine yol açmaz.
- **Kişisel veriler:** CRM notlarındaki iletişim bilgileri varsayılan olarak maskelenir; temsilci ve müşteri adları
  isteğe bağlı olarak takma adlara dönüştürülür.
- **Dosyalar:** Raporlar Linux ve macOS'ta yalnızca sahibinin okuyabileceği izinlerle yazılır. Arşiv okuyucusu arşiv
  dizininin dışına çıkmaz.
- **İstem enjeksiyonu:** Ajanlara, veri dosyalarındaki ve eski raporlardaki metinleri talimat saymamaları söylenir;
  her ajan yalnızca kendi MCP sunucularındaki araçları çağırabilir. Yerleşik araçların hiçbiri veri değiştirmez.
- **Bağımlılıklar:** CI her push'ta `pip-audit` çalıştırır; Dependabot haftalık güncelleme önerir.

## Bilinen sınırlar

- Maskeleme, yaygın e-posta, telefon ve IBAN yazımlarını tanıyan kurallara dayanır; her yazımı yakalamaz.
- Takma ad ayarları ad **sütunlarını** değiştirir. Serbest metin notlarında geçen kişi ve firma adları olduğu gibi
  kalır.
- Satış temsilcisi takma adları adın özetinden üretilir. Çalışan adlarını bilen biri eşleşmeyi hesaplayabilir; bu
  bir anonimleştirme değildir.
- İstem enjeksiyonuna karşı kurallar riski azaltır, tamamen kaldırmaz. Önemli kararlardan önce rapordaki rakamları
  `export-intel kpi` ile veya kaynak verilerle karşılaştırın.
- Windows'ta dosya izinleri klasörün izinlerinden devralınır; raporları ve token dosyalarını kullanıcı profilinizin
  altında tutun.
- Gizlilik ayarları `transport: http` ile bağlanılan uzak sunuculara iletilmez; bayrakları o sunucunun kendi
  komutunda verin.
- Ayarlar açılmadan önce üretilmiş raporlar maskelenmez.
