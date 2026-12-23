# Değişiklik günlüğü

Bu dosya projedeki önemli değişiklikleri listeler. Sürümler [Anlamsal Sürümleme](https://semver.org/lang/tr/)
kurallarını izler.

## [Yayınlanmadı]

### Eklenenler

- **Canlı API testi:** Bir ajanı örnek veriyle gerçek Claude API'si üzerinde çalıştırıp sonucu denetleyen, elle başlatılan
  GitHub Actions iş akışı (`canli-test.yml`). Ücretlidir; harcama sınırı varsayılan olarak 2 USD'dir.

## [0.6.0] — 2026-12-23

Bu sürüm yeni analiz eklemez; gerçek şirket verisiyle ve ücretli API ile güvenle kullanılabilmesi için veri okuma,
ajan döngüsü ve kurulum tarafındaki eksikleri giderir.

### Düzeltilenler: yanlış rakam üretebilen hatalar

- **Tarih ve sayı yazımları:** `05.03.2026` ay önce okunabiliyor, `1.234,56` ve `;` ile ayrılmış Türkçe Excel
  çıktıları boş veya yanlış değere dönüşebiliyordu. Yazım artık dosyadaki kanıta göre belirlenir; belirsiz kalanlar
  uyarı olarak bildirilir. Windows-1254 ve UTF-16 dosyalar okunur.
- **Yarım aylar:** Veri ay ortasında bitiyorsa son ay tahmin ve anomali hesaplarında satış düşüşü gibi görünüyordu.
  Tamamlanmamış dönemler artık bu hesaplara katılmıyor.
- **Filtreler:** `italya` / `İTALYA` gibi Türkçe `i/ı` farkları eşleşmiyordu. Hiçbir kayıtla eşleşmeyen filtre
  değerleri artık açıkça bildirilir.
- **Alacaklar:** Tarihi yazılmamış kısmi tahsilatlar ve vade tarihi olmayan alacaklar araçlar arasında farklı
  hesaplanıyordu; tek kural kullanılıyor ve vadesi bilinmeyenler ayrı satırda gösteriliyor.
- **Birim maliyet:** O ayın maliyeti ve standart maliyet yoksa ürünün önceki son aylık maliyeti kullanılıyor; önceden bu
  satışlar marj hesabından düşüyordu.
- **Stok:** Depoların sayım tarihleri farklıysa her deponun kendi son sayımı kullanılıyor.
- Yanlış yazılmış ileri tarihli tek bir fatura (ör. 2062) bütün dönemleri kaydırmıyor.
- **Yok sayılan filtreler:** Alacak tablosunda ayrı bir `country` sütunu varsa veya filtrelenecek sütun hiç yoksa ülke
  filtresi uyarısız yok sayılıp bütün veri dönüyordu. Artık müşteri kartındaki ülke kullanılıyor, sütun yoksa hata
  veriliyor. GTİP kodu olmayan bir ürün de artık bütün tarife ve kısıtlamalarla eşleşmiyor.
- **Bütçe karşılaştırması:** Bütçesi olmayan ayların satışı gerçekleşmeye katılıp oranı şişiriyordu; bu aylar dışarıda
  bırakılıp not ediliyor (`kpi` ile aynı kural).
- **ABC-XYZ:** Talep değişkenliği verinin kapsamadığı veya yarım kalan aylarla ölçülüyordu; ABC ile aynı dönemin tam
  ayları kullanılıyor.
- **Gösterge panosu:** Filtreli panoda dönem, filtrelenen ülkenin son satışında bitiyor ve satışın durduğu
  görünmüyordu; dönem artık şirket verisinin sonunda bitiyor.
- **Para birimi boş satırlar** döviz pozisyonundan düşüyor, diğer para birimlerinin payı büyüyordu; ayrı satırda
  gösteriliyor.
- `get_cost_structure` dönem parametresi tam tarih veya yıl olarak verildiğinde yanlış ayları seçiyordu. Satış dosyasında
  `unit_cost_usd` adlı ek bir sütun olması marj hesaplarını çökertiyordu.

### Düzeltilenler: kaybolan sonuçlar ve hatalar

- Akış ortasında kopan bağlantı veya geçici sunucu hatası ajanın bütün işini kaybettiriyordu; istek yeniden deneniyor.
- Raporlar yalnızca çalıştırma bittiğinde yazılıyordu. Artık her rapor ajanı biter bitmez kaydediliyor; yarıda kalan
  çalıştırmalar nedeni ile birlikte arşivde kalıyor.
- Rapor çıkmadan durdurulan veya sentez sırasında iptal edilen çalıştırmaların harcaması gösterilmiyordu.
- Kimlik bilgisi yokken komut Python hatasıyla çöküyordu; artık ne yapılacağını söyleyen bir mesaj veriyor.
- Şemaya uymayan veya zaman aşımına uğrayan yanıtlardaki araç çağrıları çalıştırılmıyor; yanıt yeniden isteniyor.
- Yanıt vermeyen bir MCP aracı ajanı süresiz bekletebiliyordu (`tool_timeout_seconds`, varsayılan 120).
- `pip install` ile kurulan pakette yapılandırma dosyaları yoktu; komutlar yalnızca depo içinde çalışıyordu.

### Eklenenler

- **Tahmini maliyet ve harcama sınırı:** her çalıştırmada tahmini tutar, `--max-cost` ve
  `orchestrator.max_cost_usd`, özel fiyatlar için `llm.prices`.
- **`export-intel init`:** varsayılan yapılandırma dosyalarını ve veri sözlüğünü çalışma dizinine yazar.
- **Ön denetim:** veri yoksa, okunamıyorsa veya seçilen dönemde satış yoksa ajanlar başlatılmaz; `ask` komutunda
  planlayıcı isteği de gönderilmez (arşivde rapor varsa soru onlardan yanıtlanabilir).
- `validate-data`: tarih sırası, belirsiz sayılar, birebir aynı satırlar, gelecek tarihli faturalar, yazım farkları,
  ters yazılmış kurlar, çelişen tahsilat bilgileri ve sıfır/negatif birim maliyet denetimleri.
- `run.json` ve `RunOutcome`: `warnings`, `interrupted` ve tahmini maliyet alanları.
- Claude Opus 5.6 ve Sonnet 5.6 için yedek modele geçiş desteği.
- CI: paketin boş bir dizinde kurulup kullanılması, kimlik bilgisi olmadan çalıştırma ve gerçek SDK ile API
  sözleşmesi testleri.

### Değişenler

- Anthropic Python SDK 2.x'e geçildi (`anthropic>=2.25,<3`); `httpx2` için üst sınır eklendi.
- CI `actions/checkout@v7` ve `actions/setup-python@v7` kullanıyor.

### Geçiş notları

- **Tanınmayan ayarlar artık hata verir.** Üç YAML dosyasında yanlış yazılmış veya kaldırılmış bir anahtar varsa komutlar
  2 koduyla durur ve doğru adı önerir.
- `company.base_currency` yalnızca `USD` olabilir. Başka bir değer rakamları çevirmiyor, yalnızca etiketi değiştiriyordu.
- Çıkış kodları: çalıştırma başlamadıysa `2`, API hatası veya eksik ana sonuçta `1`, iptalde `130`.
- Tahmin, anomali, marj ve alacak rakamları yukarıdaki düzeltmeler nedeniyle 0.5.0 raporlarından farklı çıkabilir.

## [0.5.0] — 2026-12-23

### Güvenlik

- **HTTP MCP sunucularına kimlik doğrulama:** Önceki sürümlerde `--host 0.0.0.0` ile yayınlanan bir sunucunun
  verilerini ağdaki herkes okuyabiliyordu. Artık `--auth-token-file` ile Bearer token istenir ve
  `127.0.0.1` / `localhost` dışındaki adresler token olmadan yayınlanmaz.
- `--tls-cert` / `--tls-key` ile doğrudan HTTPS, `--allowed-host` ile Host başlığı denetimi. HTTP modunda yanlış
  yazılan seçenekler yok sayılmak yerine sunucuyu durdurur.
- İstemci token'ı `bearer_token_file` ile dosyadan okur; uzak sunuculara `http://` ile bağlanmaz.
- Raporlar atomik olarak ve Linux/macOS'ta yalnızca sahibinin okuyabileceği izinlerle yazılır (dizin `0700`,
  dosya `0600`).
- Rapor arşivi sembolik bağlantıları izlemez, 10 MB'tan büyük dosyaları okumaz; araçların `limit` değerleri
  sınırlandı ve boş anahtar kelimeyle arama reddediliyor.
- Ajan istemlerine, veri dosyalarındaki ve eski raporlardaki metinleri talimat saymama kuralı eklendi.
- CI'da `pip-audit` taraması ve Dependabot; `SECURITY.md` eklendi.

### Eklenenler

- **Gizlilik modu** (`settings.yaml` → `privacy`): serbest metinlerdeki e-posta, telefon ve IBAN'lar maskelenir,
  iletişim sütunları gönderilmez (varsayılan açık); satış temsilcisi ve müşteri adları isteğe bağlı olarak takma
  adlara dönüşür.
- `export-intel security-check`: yapılandırmanın güvenlik denetimi (`--strict`, `--json`).
- `export-intel pseudonyms`: takma adların gerçek karşılıkları (yalnızca yerelde).
- `export-intel create-token`: HTTP MCP sunucuları için token dosyası oluşturur.

### Düzeltilenler

- Köşeli parantez içeren bir soru veya rapor başlığı (ör. `[/]`) analiz bittikten sonra çıktıyı çökertebiliyordu.
- Tek bir bozuk `run.json` dosyası `list_reports` aracının tamamını hataya düşürüyordu; artık atlanıyor.

### Geçiş notları

- Ağa açık HTTP sunucularınız varsa bir token dosyası oluşturup sunucuya `--auth-token-file`, istemciye
  `bearer_token_file` ekleyin.
- Uzak sunucu adresleriniz `http://` ise `https://`e geçin veya `allow_insecure_http: true` ayarlayın.
- CRM notlarındaki iletişim bilgilerinin ajanlara gitmesini istiyorsanız `redact_contact_details: false` yapın.

## [0.4.0] — 2026-12-19

### Eklenenler

- **Gösterge panosu komutu** (`export-intel kpi`): Claude API'sine istek göndermeden veri dizininden temel yönetim
  göstergelerini hesaplar ve önceki yılın aynı dönemiyle karşılaştırır: net satış, fatura/aktif/yeni müşteri
  sayısı, ortalama fatura tutarı, iskonto oranı, brüt ve katkı marjı, bütçe gerçekleşmesi (kısmi aylar gün
  oranında), açık ve vadesi geçmiş alacak, DSO, müşteri yoğunlaşması (ilk 5 payı, HHI), en büyük pazar ve
  müşteriler. Tarih verilmezse dönem verideki son fatura tarihinde biter. `--json` çıktısı ve ülke/kategori
  filtreleri desteklenir; eksik tablolara dayanan göstergeler atlanıp not olarak belirtilir.
- **3 yeni MCP aracı** (toplam 58):
  - `finance__get_collection_forecast`: açık alacakların müşterinin geçmiş ödeme gecikmesine göre haftalık veya
    aylık beklenen tahsilat takvimi; beklenen tarihi geçmiş (tahsilatı belirsiz) alacaklar ayrı raporlanır.
  - `crm__get_cohort_retention`: ilk sipariş çeyreğine/yılına göre müşteri kohortlarının logo ve net ciro elde
    tutma oranları ile ağırlıklı ortalama elde tutma eğrisi.
  - `analytics__classify_abc_xyz`: ürün portföyünün ciro payı (ABC) × talep istikrarı (XYZ, aylık miktarın
    değişim katsayısı) sınıflaması ve sınıf bazında stok/tedarik politikası önerileri.
- Alacak ve Kredi Risk, Müşteri Kayıp, Müşteri Segmentasyon, Stok ve Tedarik ile Talep ve Mevsimsellik ajanlarının
  talimatları yeni araçları kullanacak şekilde genişletildi.
- CI duman testine `export-intel kpi` eklendi.
- CI, kullanımdan kalkan Node.js 20 yerine Node.js 24 ile çalışan `actions/checkout@v5` ve
  `actions/setup-python@v6` sürümlerine yükseltildi.

### Değişenler

- Açık alacak hesabı (`open_receivables`) ve müşteri ödeme gecikmesi (`payment_delays`) `export_intel.data.metrics`
  modülüne taşındı; finans MCP sunucusu ve gösterge panosu aynı hesabı kullanıyor.

## [0.3.0] — 2026-12-19

### Değişenler

- **MCP Python SDK 2.x'e geçildi** (`mcp>=2.4,<3`).
  - Sunucular `FastMCP` yerine `MCPServer` (`mcp.server.mcpserver`) kullanıyor. HTTP taşımada `--host` / `--port`
    değerleri SDK 2.x'in beklediği gibi `run()` çağrısına aktarılıyor; komut satırı seçenekleri değişmedi.
  - HTTP MCP sunucularına bağlantı, kaldırılan `streamablehttp_client` yerine `streamable_http_client` ve
    `httpx2` istemcisiyle yapılıyor. `mcp_servers.yaml` içindeki `headers` ve önceki zaman aşımı değerleri
    (30 sn bağlantı, 300 sn okuma) korunuyor.
  - SDK 2.x'te senkron araç fonksiyonları ayrı iş parçacıklarında çalışır; araçlar artık birbirini beklemeden
    paralel yanıt verebilir. `DataStore` önbelleği bu eşzamanlı çağrılara karşı kilitle korunuyor.
  - SDK 2.x, `ToolError` dışındaki hataların mesajını modelden gizler. Sunucular bu yüzden `ExportMCPServer` alt
    sınıfını kullanıyor: parametre ve veri hataları (`ValueError`, `LookupError`) eskisi gibi açıklayıcı mesajla
    ajana iletiliyor, beklenmeyen hataların iç ayrıntıları ise gizli kalıyor.
- **Python 3.11+ gerekiyor.** MCP SDK 2.x Python 3.10'u desteklemiyor (Python 3.10 Ekim 2026'da ömrünü
  tamamladı). CI matrisi Python 3.11–3.14 oldu.
- Yeni doğrudan bağımlılık: `httpx2>=2.5`; alt sınırlar yükseltildi: `pydantic>=2.12`, `anyio>=4.9`.

### Eklenenler

- `--transport streamable-http` ile başlatılan gerçek bir MCP sunucusuna HTTP üzerinden bağlanan entegrasyon testi.

## [0.2.0] — 2026-12-19

### Eklenenler

- **Örnek veri üreteci** (`export-intel sample-data`): veri sözlüğündeki 18 tablonun tamamını içeren, tutarlı ve
  deterministik sentetik bir ihracat veri seti üretir (12 ülke, 25 ürün, 60 müşteri; CSV, Parquet veya Excel).
  Veri seti, ajanların bulması beklenen örüntüleri içerir: mevsimsellik, sipariş vermeyi bırakan ve ödemeleri
  geciken müşteriler, zarar eden ürünler, yüksek iskontolar, stok darboğazları, satış yapılmayan aday pazarlar.
- **Veri denetimi** (`export-intel validate-data`): eksik sütunlar, okunamayan tarih/sayı değerleri, boş zorunlu
  hücreler, birincil anahtar tekrarları, tablolar arası referans hataları, iş kuralı ihlalleri ve veri kapsamı
  (satış geçmişi, maliyet ve kur kapsamı). `--json` ve `--strict` seçenekleriyle CI'da kullanılabilir.
- **Rapor arşivi komutu** (`export-intel reports`): önceki çalıştırmaları listeler ve özetlerini gösterir.
- Veri şemasına birincil anahtar ve tablolar arası referans tanımları.
- **Test paketi** (pytest): veri katmanı, 55 MCP aracının tamamı, ajan araç kullanım döngüsü, Claude istemcisi,
  orkestratör ve planlayıcı, CLI, yapılandırma, raporlama ve gerçek stdio MCP entegrasyonu. Testler Claude
  API'sine istek göndermez.
- **GitHub Actions CI**: Ruff, Linux (Python 3.10–3.13) ve Windows (Python 3.12) test matrisi, CLI duman testi.

### Düzeltilenler

- `mcp` bağımlılığı `>=1.10,<2` ile sınırlandı. MCP Python SDK 2.x'te `streamablehttp_client` kaldırıldığı için
  paket temiz bir kurulumda içe aktarılamıyordu.
- Aynı sütunda saatli ve saatsiz yazılmış tarihler (`2026-01-31` / `2026-01-31 18:00`) artık doğru okunuyor;
  önceden ilk satırın biçimine uymayan değerler sessizce boş tarihe dönüşüp analizlerden düşüyordu.
- `reports` MCP sunucusunda `..` gibi adlarla rapor dizininin dışına çıkılabilmesi engellendi.
- Geçersiz `period` değerleri `"NaT"` metni yerine boş değer olarak okunuyor; dönem eşleşmelerinde yanlış
  eşleşme olmuyor.
- Komut satırında verilen göreli `--data-dir` / `--reports-dir` yolları artık yapılandırma dizinine değil, komutun
  çalıştırıldığı dizine göre çözülüyor.
- Windows'ta çıktı dosyaya yönlendirildiğinde Türkçe karakterler nedeniyle oluşan kodlama hataları giderildi.
- Hata mesajlarındaki köşeli parantezler Rich işaretlemesi olarak yorumlanmıyor.

## [0.1.0]

- İlk sürüm: 20 uzman ajan, 10 özel MCP sunucusu (55 araç), orkestratör, planlayıcı, hazır iş akışları ve
  `export-intel` komut satırı arayüzü.
