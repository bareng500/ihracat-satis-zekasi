# İhracat Satış Zekâsı (Export Sales Intelligence)

[![CI](https://github.com/bareng500/ihracat-satis-zekasi/actions/workflows/ci.yml/badge.svg)](https://github.com/bareng500/ihracat-satis-zekasi/actions/workflows/ci.yml)

İhracat yapan şirketler için **20 yapay zekâ ajanından** oluşan bir analiz platformu. Ajanlar şirketin satış,
maliyet, müşteri, lojistik, kur, pazar ve mevzuat verilerini **özel MCP sunucuları** üzerinden sorgular. Geçmiş
satışları analiz eder, gelecek satışları tahmin edip yorumlar, ürün ve müşteri bazında kârlılığı ölçer, riskleri
ve büyüme fırsatlarını belirler. Bulgular, yönetim için tek bir yönetici özetinde birleştirilir.

Ajanlar [Claude](https://www.anthropic.com/claude) modelleriyle çalışır. Her ajan kendi uzmanlık alanına ait MCP
araçlarını kullanarak çok adımlı bir analiz yürütür ve sonucunu yapılandırılmış (JSON şemalı) bir rapor olarak
teslim eder.

---

## İçindekiler

- [Özellikler](#özellikler)
- [Mimari](#mimari)
- [Ajanlar](#ajanlar)
- [MCP sunucuları ve araçlar](#mcp-sunucuları-ve-araçlar)
- [Hazır iş akışları](#hazır-iş-akışları)
- [Kurulum](#kurulum)
- [Hızlı başlangıç (örnek veriyle)](#hızlı-başlangıç-örnek-veriyle)
- [Claude API kimlik doğrulaması](#claude-api-kimlik-doğrulaması)
- [Verilerin hazırlanması](#verilerin-hazırlanması)
- [Yapılandırma](#yapılandırma)
- [Kullanım (komut satırı)](#kullanım-komut-satırı)
- [Maliyet ve harcama sınırı](#maliyet-ve-harcama-sınırı)
- [Kullanım (Python API)](#kullanım-python-api)
- [Çıktılar ve rapor arşivi](#çıktılar-ve-rapor-arşivi)
- [MCP sunucularını bağımsız çalıştırma](#mcp-sunucularını-bağımsız-çalıştırma)
- [Güvenlik ve gizlilik](#güvenlik-ve-gizlilik)
- [Genişletme](#genişletme)
- [Testler ve geliştirme](#testler-ve-geliştirme)
- [Proje yapısı](#proje-yapısı)

---

## Özellikler

- **20 uzman ajan**: satış performansı, satış tahmini, mevsimsellik, ürün ve müşteri kârlılığı, segmentasyon,
  pazar/ülke analizi, fiyatlandırma, kur riski, lojistik maliyeti, gümrük mevzuatı, rakip istihbaratı, stok ve
  tedarik, alacak riski, müşteri kaybı, anomali tespiti, ihracat teşvikleri, büyüme fırsatları, senaryo
  simülasyonu ve yönetici özeti.
- **10 özel MCP sunucusu, 58 araç**: ERP, finans (tahsilat tahmini dahil), CRM (kohort analizi dahil), döviz,
  lojistik, dış ticaret mevzuatı, pazar istihbaratı, stok/üretim, analitik motoru (tahmin, mevsimsellik, anomali,
  esneklik, senaryo, ABC-XYZ) ve rapor arşivi.
- **Model çağrısı yapmadan gösterge panosu** (`export-intel kpi`): ciro, büyüme, marj, bütçe gerçekleşmesi,
  alacak/DSO ve müşteri yoğunlaşması saniyeler içinde, önceki yılın aynı dönemiyle karşılaştırmalı.
- **Orkestratör**:
  - Ajanları bağımlılık sırasına göre çalıştırır; birbirinden bağımsız ajanlar paralel çalışır.
  - Bir ajanın bulgularını, ona bağımlı ajanlara bağlam olarak aktarır.
  - Serbest metin sorular için hangi ajanların çalışacağına bir planlayıcı karar verir.
  - Veriyi ajanlar başlamadan önce denetler: veri yoksa veya dönemde satış bulunmuyorsa çalıştırma başlamaz.
  - Her raporu, ajanı biter bitmez kaydeder; çalıştırma yarıda kalırsa tamamlanan raporlar kaybolmaz.
- **Sentez**: Yönetici Özeti ajanı tüm raporları birleştirir. Ana rakamları doğrular, çelişkileri çözer, önceki
  dönemin raporuyla karşılaştırır ve önceliklendirilmiş bir aksiyon listesi çıkarır.
- **Yapılandırılmış raporlar**: Her ajan raporu aynı yapıda üretilir:
  - bulgular ve kanıtları,
  - metrikler,
  - sorumlusu ve önceliği belli öneriler,
  - riskler, veri eksiklikleri ve güven düzeyi.

  Raporlar hem JSON hem Markdown olarak arşivlenir.
- **Esnek yapılandırma**: Model ve efor seviyesi, ajan bazında ayarlanabilir; ajanlar devre dışı bırakılabilir.
  Paralellik ve geriye bakış süresi YAML dosyalarından yönetilir.
- **Verimli model kullanımı**:
  - Akışlı (streaming) istekler.
  - Sistem istemi, araç tanımları ve konuşma geçmişi için prompt caching.
  - Ayarlanabilir efor seviyesi.
  - Güvenlik reddi durumunda sunucu tarafında yedek modele geçiş (server-side fallback).
- **Harcama takibi**: Her çalıştırmanın tahmini maliyeti gösterilir; [harcama sınırı](#maliyet-ve-harcama-sınırı)
  konabilir.
- **Güvenlik ve gizlilik**: CRM notlarındaki iletişim bilgileri Claude'a gönderilmeden maskelenir; temsilci ve
  müşteri adları takma adlara dönüştürülebilir. Ağa açılan MCP sunucuları token ister. `export-intel
  security-check` yapılandırmadaki açıkları listeler.
- **Veri formatı bağımsızlığı**: Parquet, CSV veya Excel dosyaları doğrudan okunur. Türkçe Excel çıktısındaki
  yazımlar (`;` ayırıcı, `1.234,56`, `05.03.2026`, Windows-1254) tanınır; belirsiz kalan değerler uyarı olarak
  bildirilir.

## Mimari

```mermaid
flowchart TB
    U["Kullanıcı<br/>CLI · Python API"] --> O["Orkestratör"]
    O -->|"serbest metin soru"| P["Planlayıcı<br/>(ajan seçimi)"]
    P --> O
    O --> Z["Zamanlayıcı<br/>bağımlılık sırası · paralel yürütme"]
    Z --> A["19 uzman ajan"]
    A -->|"bulgular"| X["Yönetici Özeti<br/>(sentez ajanı)"]
    A <-->|"araç kullanım döngüsü"| C(("Claude"))
    X <--> C
    A -->|"MCP araç çağrıları"| M["MCP bağlantı yöneticisi"]
    X -->|"MCP araç çağrıları"| M
    M --> S1["erp"] & S2["finance"] & S3["crm"] & S4["fx"] & S5["logistics"]
    M --> S6["trade"] & S7["market"] & S8["inventory"] & S9["analytics"] & S10["reports"]
    S1 & S2 & S3 & S4 & S5 & S6 & S7 & S8 & S9 --> D[("data/<br/>Parquet · CSV · Excel")]
    S10 --> R[("reports/<br/>rapor arşivi")]
    O -->|"JSON + Markdown"| R
```

**Akış**

1. Orkestratör veri dizinini denetler. Tablo yoksa, satış tablosu okunamıyorsa veya seçilen dönemde satış yoksa
   çalıştırma başlamaz; hiçbir kayıtla eşleşmeyen filtreler uyarı olarak bildirilir.
2. Yalnızca seçilen ajanların ihtiyaç duyduğu MCP sunucuları başlatılır. stdio sunucuları alt süreç olarak
   çalışır; HTTP sunucularına ağ üzerinden bağlanılır.
3. Her ajan yalnızca kendisine tanımlı sunucuların araçlarını görür. Araç adları `sunucu__araç` biçimindedir,
   ör. `finance__get_product_margins`.
4. Ajan, Claude ile çok turlu bir araç kullanım döngüsü yürütür. Araç girdileri çalıştırılmadan önce JSON
   şemasına göre doğrulanır. Bağımsız araç çağrıları paralel yapılır.
5. Ajan, araç bütçesi (`max_tool_iterations`) dolduğunda topladığı verilerle raporunu tamamlar.
6. Ajan, nihai raporunu `AgentReport` JSON şemasına uygun olarak üretir. Rapor hemen `reports/<run_id>/` altına
   yazılır.
7. Bağımlı ajanlar, bağlı oldukları ajanların raporlarını bağlam olarak alır. Örneğin Stok ve Tedarik ajanı,
   Satış Tahmini ajanının bulgularını kullanır.
8. Sentez ajanı tüm raporları birleştirir; özet ve çalıştırma manifestosu aynı dizine eklenir.

## Ajanlar

| # | Ajan (`ad`) | Uzmanlık | MCP sunucuları | Bağımlılıklar |
|---|---|---|---|---|
| 1 | Satış Performans Analisti (`sales_performance`) | Ciro, hacim, fiyat-hacim-karma etkisi, büyüme, hedef gerçekleşme | erp, finance, analytics | – |
| 2 | Satış Tahmin Uzmanı (`sales_forecast`) | Aylık/çeyreklik tahmin, güven aralıkları, senaryolar, huni ile çapraz kontrol | erp, analytics, crm, market | demand_seasonality |
| 3 | Talep ve Mevsimsellik Analisti (`demand_seasonality`) | Mevsimsel endeksler, trend, talep değişkenliği | erp, analytics, market | – |
| 4 | Ürün Kârlılık Analisti (`product_profitability`) | Ürün bazında brüt/katkı marjı, maliyet yapısı, zarar eden ürünler | erp, finance, logistics, fx | – |
| 5 | Müşteri Kârlılık Analisti (`customer_profitability`) | Müşteri katkı payı, hizmet maliyeti, finansman maliyeti, balina eğrisi | erp, finance, crm, logistics | – |
| 6 | Müşteri Segmentasyon Uzmanı (`customer_segmentation`) | RFM segmentleri, segment geçişleri, segment stratejileri | crm, erp, analytics | – |
| 7 | Pazar ve Ülke Analisti (`market_country`) | Ülke performansı, pazar payı, pazar cazibesi, portföy sınıflaması | erp, market, trade | – |
| 8 | Fiyatlandırma Stratejisti (`pricing_strategy`) | Fiyat gerçekleşmesi, iskonto sızıntısı, esneklik, fiyat önerileri | erp, finance, market, analytics | product_profitability, competitor_intelligence |
| 9 | Döviz Kuru Risk Analisti (`currency_risk`) | Döviz pozisyonu, kur etkisi, ±%10 şok duyarlılığı, korunma önerileri | fx, erp, finance, analytics | – |
| 10 | Lojistik ve Navlun Maliyet Analisti (`logistics_cost`) | Navlun maliyeti, hat ve taşıyıcı performansı, teslim şekli yükü | logistics, erp | – |
| 11 | Gümrük ve Dış Ticaret Mevzuat Uzmanı (`trade_compliance`) | Gümrük vergisi yükü, STA fırsatları, kısıtlama kontrolleri | trade, erp | – |
| 12 | Rakip İstihbarat Analisti (`competitor_intelligence`) | Rakip fiyat trendleri, fiyat endeksi, rekabet tehditleri | market, erp | – |
| 13 | Stok ve Tedarik Planlama Uzmanı (`inventory_supply`) | Stok kapsama, kritik/fazla stok, ABC-XYZ stok politikası, kapasite-talep uyumu | inventory, erp, analytics | sales_forecast |
| 14 | Alacak ve Kredi Risk Analisti (`credit_risk`) | Alacak yaşlandırma, ödeme davranışı, limit kullanımı, tahsilat önceliği ve takvimi | finance, crm, erp | – |
| 15 | Müşteri Kayıp ve Elde Tutma Analisti (`churn_retention`) | Sipariş düşüşü sinyalleri, kohort elde tutma, risk altındaki ciro, elde tutma planı | crm, erp, analytics | customer_segmentation |
| 16 | Anomali Tespit Uzmanı (`anomaly_detection`) | Olağandışı fiyat, iskonto, marj, hacim ve navlun hareketleri | erp, finance, logistics, analytics | – |
| 17 | İhracat Teşvik ve Destek Uzmanı (`export_incentives`) | Teşvik programı eşleştirme, tahmini fayda | trade, erp, finance | – |
| 18 | Büyüme Fırsatları Stratejisti (`growth_opportunity`) | Beyaz alan, yeni pazarlar, çapraz satış, 90 günlük plan | market, erp, crm, trade | market_country, customer_segmentation |
| 19 | Senaryo ve Duyarlılık Simülasyon Uzmanı (`scenario_simulation`) | Kur, navlun, hammadde, fiyat ve talep senaryoları; duyarlılık sıralaması | analytics, erp, finance, fx | sales_forecast, currency_risk, product_profitability |
| 20 | Yönetici Özeti ve Sentez Ajanı (`executive_summary`) | Tüm bulguların birleştirilmesi, rakam doğrulama, önceki raporla karşılaştırma | reports, erp | (sentez) |

> Bağımlılıklar "yumuşaktır". Bağımlı olunan ajan aynı çalıştırmada yoksa ajan yine çalışır, yalnızca o ajanın
> bulgularını bağlam olarak almaz.

## MCP sunucuları ve araçlar

Tüm sunucular [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) 2.x (`MCPServer`) ile yazılmıştır ve
`src/export_intel/mcp_servers/` altındadır. Her araç `{"meta": {...}, "data": ...}` biçiminde JSON döndürür.
`meta` alanı satır sayısı, kırpılma bilgisi ve notları içerir.

| Sunucu | Modül | Araçlar |
|---|---|---|
| `erp` | `erp_server` | `get_data_coverage`, `get_sales_summary`, `get_sales_timeseries`, `compare_periods`, `get_top_entities`, `get_sales_transactions`, `get_product_catalog`, `get_price_volume_history` |
| `finance` | `finance_server` | `get_product_margins`, `get_customer_margins`, `get_cost_structure`, `get_budget_vs_actual`, `get_receivables_aging`, `get_payment_behavior`, `get_collection_forecast` |
| `crm` | `crm_server` | `get_customers`, `get_customer_profile`, `get_rfm_metrics`, `get_pipeline`, `get_customer_activity`, `get_order_trend_signals`, `get_cohort_retention` |
| `fx` | `fx_server` | `get_fx_rates`, `get_fx_volatility`, `get_currency_exposure`, `convert_amount`, `get_fx_impact_on_revenue` |
| `logistics` | `logistics_server` | `get_shipments`, `get_freight_cost_summary`, `get_lane_performance`, `get_incoterm_analysis` |
| `trade` | `trade_regulation_server` | `get_product_hs_codes`, `get_tariff_rates`, `get_trade_agreements`, `check_trade_restrictions`, `get_export_incentives`, `get_tariff_exposure` |
| `market` | `market_intel_server` | `get_competitor_prices`, `compare_price_position`, `get_market_size`, `get_market_share_estimate`, `get_market_attractiveness` |
| `inventory` | `inventory_server` | `get_inventory_levels`, `get_stock_coverage`, `get_reorder_alerts`, `get_production_capacity` |
| `analytics` | `analytics_server` | `forecast_sales` (Holt-Winters / Holt / mevsimsel naif, geri test MAPE), `analyze_seasonality`, `detect_anomalies` (robust z-skoru), `estimate_price_elasticity` (log-log regresyon), `run_scenario`, `compute_concentration` (HHI, Pareto), `classify_abc_xyz` (ciro payı × talep istikrarı) |
| `reports` | `report_store_server` | `list_reports`, `get_report_summary`, `get_agent_report`, `get_latest_agent_report`, `search_reports` |

**Kârlılık hesabı:**

| Kalem | Hesaplama |
|---|---|
| Satılan malın maliyeti | `product_costs` tablosundaki aylık birim maliyet; o ay için kayıt yoksa `products.standard_cost_usd`, o da yoksa ürünün daha önceki son aylık maliyeti. Hiçbiri yoksa satır marj hesabına girmez ve not olarak bildirilir. |
| Lojistik maliyeti | `shipments` tablosundan, fatura bazında satış tutarına orantılı olarak dağıtılır |
| Brüt marj | Net satış − satılan malın maliyeti |
| Katkı marjı | Brüt marj − lojistik maliyeti |

**Tamamlanmamış dönemler:** Veri ayın ortasında bitiyorsa o ay tahmin, mevsimsellik ve anomali hesaplarına katılmaz;
yarım ayın cirosu satışlarda düşüş gibi görünmez. Veri ayın ortasında başlıyorsa ilk ay için de aynısı geçerlidir.
Dışarıda bırakılan dönem araç sonucunda not olarak belirtilir.

**Yeni analiz araçlarının yöntemi:**

| Araç | Yöntem |
|---|---|
| `finance__get_collection_forecast` | Beklenen tahsilat tarihi = vade + müşterinin son 12 ayda tahsil edilen faturalarındaki tutar ağırlıklı ortalama gecikmesi. Haftalık/aylık takvim; beklenen tarihi geçmiş (tahsilatı belirsiz) alacaklar ayrıca raporlanır. |
| `crm__get_cohort_retention` | Müşteriler ilk sipariş çeyreğine/yılına göre kohortlanır; her dönem için sipariş veren müşteri oranı (logo elde tutma) ve ilk dönem cirosuna oran (net ciro elde tutma) ile kohort büyüklüğüyle ağırlıklı ortalama eğri. |
| `analytics__classify_abc_xyz` | ABC: kümülatif ciro payı %80 / %95 eşikleri. XYZ: aylık miktarın değişim katsayısı (CV ≤ 0,5 X, ≤ 1,0 Y, üstü Z; satış olmayan aylar 0). Her sınıf için stok/tedarik politikası önerisi. |

## Hazır iş akışları

`config/workflows.yaml` içinde tanımlıdır. Hepsinin sonunda Yönetici Özeti ajanı sentez yapar.

| İş akışı | Başlık | Ajanlar |
|---|---|---|
| `monthly_review` | Aylık Performans Değerlendirmesi | sales_performance, product_profitability, customer_profitability, market_country, credit_risk, anomaly_detection |
| `quarterly_forecast` | Çeyreklik Tahmin ve Planlama | demand_seasonality, sales_forecast, inventory_supply, currency_risk, scenario_simulation |
| `profitability_deep_dive` | Kârlılık Derin Analizi | product_profitability, customer_profitability, competitor_intelligence, pricing_strategy, logistics_cost, currency_risk |
| `market_expansion` | Pazar Genişleme Stratejisi | market_country, competitor_intelligence, trade_compliance, export_incentives, customer_segmentation, growth_opportunity |
| `risk_assessment` | Risk Değerlendirmesi | currency_risk, credit_risk, customer_segmentation, churn_retention, trade_compliance, anomaly_detection |
| `customer_360` | Müşteri 360° Analizi | customer_segmentation, customer_profitability, churn_retention, credit_risk, growth_opportunity |
| `full_analysis` | Kapsamlı İhracat Analizi | 19 uzman ajanın tamamı |

## Kurulum

Gereksinimler: **Python 3.11+** (MCP Python SDK 2.x gereksinimi) ve bir Claude API hesabı.

```bash
git clone https://github.com/bareng500/ihracat-satis-zekasi.git
cd ihracat-satis-zekasi

python -m venv .venv
# Linux / macOS
source .venv/bin/activate
# Windows (PowerShell)
.venv\Scripts\Activate.ps1

pip install -e .
```

Kurulumdan sonra `export-intel` komutu kullanılabilir. Aynı arayüze `python -m export_intel` ile de
erişilebilir.

**Depoyu klonlamadan:** Paketi doğrudan kurup varsayılan yapılandırma dosyalarını boş bir çalışma dizinine
yazabilirsiniz. `init` var olan dosyalara dokunmaz.

```bash
pip install "git+https://github.com/bareng500/ihracat-satis-zekasi.git"
export-intel init ihracat-analizi       # config/*.yaml ve data/README.md
cd ihracat-analizi
```

## Hızlı başlangıç (örnek veriyle)

Kendi verilerinizi hazırlamadan önce platformu sentetik bir veri setiyle deneyebilirsiniz:

```bash
export-intel sample-data --output data          # 18 tabloluk, 36 aylık örnek ihracat verisi
export-intel validate-data --data-dir data      # veri denetimi
export-intel kpi --data-dir data                # gösterge panosu (Claude API gerekmez)
export-intel run sales_performance              # ilk analiz (Claude API kimlik bilgisi gerekir)
export-intel reports                            # rapor arşivi
```

Örnek veri seti deterministiktir (`--seed` aynıysa aynı veri üretilir) ve analizlerde bulunması beklenen
örüntüler içerir: mevsimsellik (Ağustos dip), sipariş vermeyi bırakan ve ödemeleri geciken müşteriler, zarar
eden ürünler, yüksek iskontolu faturalar, stok darboğazları ve satış yapılmayan aday pazarlar.

| Seçenek | Açıklama |
|---|---|
| `--output`, `-o` | Çıktı dizini (varsayılan: `settings.yaml` → `data_dir`) |
| `--months`, `-m` | Satış geçmişi uzunluğu, 6–120 ay (varsayılan 36) |
| `--end-month` | Verinin son ayı, `YYYY-AA` (varsayılan: geçen ay) |
| `--seed` | Rastgelelik tohumu (varsayılan 42) |
| `--format`, `-f` | `csv`, `parquet` veya `xlsx` |
| `--overwrite` | Dizindeki aynı biçimli dosyaların üzerine yazar; aksi halde mevcut veri korunur |

> Örnek veriler tamamen sentetiktir. Gümrük vergisi, ticaret anlaşması, kısıtlama, teşvik, rakip ve pazar
> tablolarındaki oran ve tutarlar yalnızca örnek amaçlıdır; gerçek mevzuatı yansıtmaz.

## Claude API kimlik doğrulaması

Uygulama Anthropic Python SDK'sını kullanır; kimlik bilgisi SDK tarafından otomatik olarak bulunur. İki yol
vardır:

1. **Önerilen — tarayıcıyla oturum açma.** [Anthropic CLI](https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart) (`ant`) ile bir kez
   aşağıdaki komutu çalıştırın. API anahtarı oluşturmanız gerekmez.

   ```bash
   ant auth login
   ```

2. **Alternatif — API anahtarı.** [Claude Console](https://console.anthropic.com/) üzerinden bir API anahtarı
   oluşturup `ANTHROPIC_API_KEY` ortam değişkenine atayın.

Kimlik bilgileri hiçbir yapılandırma dosyasına yazılmaz ve depoya eklenmez.

## Verilerin hazırlanması

Şirket verilerini `data/` dizinine (veya `--data-dir` ile göstereceğiniz bir dizine) koyun. Her tablo
`<tablo>.parquet`, `<tablo>.csv` veya `<tablo>.xlsx` olarak okunur.

| Tablo | İçerik |
|---|---|
| `sales` | Fatura satırları (zorunlu ana tablo) |
| `products`, `product_costs` | Ürün kataloğu ve aylık birim maliyetler |
| `customers`, `receivables` | Müşteri ana verisi ve alacaklar |
| `budget` | Aylık satış hedefleri |
| `opportunities`, `activities` | CRM satış hunisi ve müşteri etkileşimleri |
| `shipments` | Sevkiyatlar ve lojistik maliyetleri |
| `fx_rates` | Günlük döviz kurları |
| `tariffs`, `trade_agreements`, `trade_restrictions`, `export_incentives` | Dış ticaret mevzuatı |
| `competitor_prices`, `market_data` | Pazar ve rakip verileri |
| `inventory`, `production_capacity` | Stok ve üretim kapasitesi |

Zorunlu ve isteğe bağlı sütunların tam listesi ile tarih, sayı ve CSV yazım kuralları için
**[data/README.md](data/README.md)** dosyasına bakın.
Bir tablo eksikse yalnızca o tabloya dayanan araçlar devre dışı kalır. Ajanlar bu durumu raporlarında
"veri eksiklikleri" başlığı altında belirtir.

### Verileri denetleme

Analizden önce veri dizinini denetleyin. Denetim, model çağrısı yapmaz ve saniyeler içinde biter:

```bash
export-intel validate-data                       # settings.yaml → data_dir
export-intel validate-data --data-dir veri/2026  # belirli bir dizin
export-intel validate-data --json                # makine tarafından okunabilir çıktı
export-intel validate-data --strict              # uyarılarda da hata koduyla çıkar (CI için)
```

| Denetim | Örnek |
|---|---|
| Şema | Eksik zorunlu sütunlar, aynı adlı sütunlar, okunamayan dosyalar, boş tablolar |
| Tür dönüşümü | Tarih/sayı olarak okunamayan değerler (`31/02/2026`, `abc`) ve boş zorunlu hücreler |
| Belirsiz yazım | Binlik mi ondalık mı olduğu anlaşılamayan sayılar (`1.234`); `05/03/2026` gibi tarihlerin hangi sırayla okunduğu |
| Tekrar | Birincil anahtarı tekrarlayan satırlar (ör. aynı `customer_id`), birebir aynı satış satırları |
| Yazım farkı | Aynı ülkenin veya kategorinin birden fazla biçimde yazılması (`Almanya` / `ALMANYA`) |
| Referans | Satıştaki müşteri/ürün kodlarının ana verilerde bulunmaması |
| İş kuralları | Sıfır/negatif miktar veya birim maliyet, gelecek tarihli fatura, vade tarihi faturadan önce, sıfır veya ters yazılmış kur, tahsilat tarihi ile tutarının çelişmesi, aralık dışı olasılık |
| Kapsam | Satış geçmişi uzunluğu, maliyeti bulunmayan ürünler, kuru bulunmayan para birimleri |

Hatalar giderilmeden analiz çalıştırılabilir; ancak ilgili araçlar eksik veya yanlış sonuç üretebilir. Çıkış kodu
hata varsa `1`, yoksa `0` olur.

## Yapılandırma

Tüm ayarlar `config/` dizinindeki üç YAML dosyasındadır. Tanınmayan bir ayar veya ajan adı hata verir ve
çalıştırma başlamaz; yanlış yazılmış bir gizlilik veya harcama ayarı sessizce yok sayılmaz.

### `config/settings.yaml`

| Bölüm | Açıklama |
|---|---|
| `company` | Şirket adı, merkez ülke, raporlama ve yerel para birimi, sektör, mali yıl başlangıcı. Ajan istemlerine bağlam olarak eklenir. Raporlama para birimi (`base_currency`) yalnızca USD olabilir. |
| `language` | Raporların dili (varsayılan `Türkçe`). |
| `data_dir`, `reports_dir` | Veri ve rapor dizinleri. Göreli yollar proje köküne göre çözülür. |
| `llm` | `default_model` (varsayılan `claude-opus-5-5`), `default_effort` (`low`…`max`), `max_tokens`, `refusal_fallback`, `prompt_caching`, zaman aşımı ve yeniden deneme, `prices` (maliyet tahmininde kullanılan fiyatlar). |
| `orchestrator` | Planlayıcı modeli ve eforu, `max_parallel_agents` (aynı anda çalışan ajan sayısı), `default_lookback_months` (tarih verilmezse analiz edilen son N tam ay), `max_cost_usd` ([harcama sınırı](#maliyet-ve-harcama-sınırı)). |
| `privacy` | Claude'a gönderilen kişisel verilerin azaltılması: `redact_contact_details` (varsayılan açık), `pseudonymize_sales_reps`, `pseudonymize_customers`. Bkz. [Güvenlik ve gizlilik](#güvenlik-ve-gizlilik). |
| `agent_defaults` | `max_tool_iterations` (ajan başına azami model↔araç turu), `max_tool_result_chars`. |
| `agents` | Ajan bazında geçersiz kılmalar: `enabled`, `model`, `effort`, `max_tool_iterations`. |

Örnek — bir ajanı devre dışı bırakmak ve başka bir ajanı farklı bir modelle çalıştırmak:

```yaml
agents:
  export_incentives:
    enabled: false
  logistics_cost:
    model: "claude-sonnet-5-5"
    effort: "medium"
```

### `config/mcp_servers.yaml`

Ajanların bağlandığı MCP sunucuları burada tanımlanır.

- `${PYTHON}` yer tutucusu, uygulamayı çalıştıran Python yorumlayıcısıyla değiştirilir; böylece sunucular aynı
  sanal ortamda başlar.
- `pass_data_paths: true` (varsayılan) olduğunda veri ve rapor dizinleri sunucuya `--data-dir` /
  `--reports-dir` argümanları olarak geçirilir. Gizlilik ayarları da bayrak olarak eklenir.
- `tool_timeout_seconds`: Tek bir araç çağrısının azami süresi (varsayılan 120). Yanıt vermeyen araç ajanı
  bekletmez; ajan hatayı görür ve devam eder.
- `bearer_token_file`: HTTP sunucusuna gönderilecek token'ın dosyası. Token'ı YAML'a yazmayın.
- Uzak sunucularda `https://` zorunludur; güvenli bir iç ağda `allow_insecure_http: true` ile bilinçli olarak
  şifresiz bağlantıya izin verilebilir.

Uzak (HTTP) bir sunucu tanımı örneği:

```yaml
servers:
  erp:
    description: "Merkezi ERP MCP sunucusu"
    transport: http
    url: "https://mcp.sirket.local:8101/mcp"
    bearer_token_file: "~/.config/export-intel/erp.token"
    pass_data_paths: false
```

### `config/workflows.yaml`

Hazır iş akışlarını tanımlar. Bir adımın görevini iş akışına özel olarak değiştirmek için `task` alanı
kullanılabilir:

```yaml
workflows:
  germany_focus:
    title: "Almanya Pazarı Odak Analizi"
    steps:
      - agent: market_country
        task: "Almanya pazarındaki performansı rakipler ve pazar büyümesiyle birlikte değerlendir."
      - agent: pricing_strategy
      - agent: churn_retention
    synthesizer: executive_summary
```

## Kullanım (komut satırı)

### Bilgi komutları

```bash
export-intel init            # varsayılan config/ dosyalarını ve veri sözlüğünü çalışma dizinine yazar
export-intel agents          # 20 ajanı, MCP sunucularını ve bağımlılıklarını listeler
export-intel workflows       # hazır iş akışlarını listeler
export-intel mcp-servers     # yapılandırılmış MCP sunucularını listeler
export-intel mcp-tools       # sunuculara bağlanır ve ajanların göreceği araçları listeler
export-intel mcp-tools --server finance --server fx
export-intel reports         # rapor arşivindeki önceki çalıştırmalar
export-intel reports 20261216-093015-a1b2c3   # bir çalıştırmanın özeti
export-intel security-check  # yapılandırmayı güvenlik açısından denetler (--strict: uyarıda da hata kodu)
export-intel pseudonyms      # raporlardaki takma adların gerçek karşılıkları (yalnızca yerelde)
export-intel create-token erp.token   # HTTP MCP sunucusu için token dosyası oluşturur
```

Veri komutları (`sample-data`, `validate-data`) için [Hızlı başlangıç](#hızlı-başlangıç-örnek-veriyle) ve
[Verileri denetleme](#verileri-denetleme) bölümlerine bakın.

### Gösterge panosu (model çağrısı yapmadan)

`export-intel kpi`, Claude API'sine istek göndermeden veri dizininden temel yönetim göstergelerini hesaplar ve
önceki yılın aynı dönemiyle karşılaştırır. Ajan çalıştırmadan önce hızlı bir durum tespiti veya günlük/haftalık
izleme için kullanılabilir. Hesaplar MCP araçlarıyla aynı yardımcıları kullandığından rakamlar ajan raporlarıyla
tutarlıdır.

```bash
export-intel kpi                                         # verideki son 12 ay (son fatura tarihine kadar)
export-intel kpi --months 3 --country Almanya            # son 3 ay, yalnızca Almanya
export-intel kpi --start 2026-01-01 --end 2026-06-30     # belirli dönem
export-intel kpi --json > kpi.json                       # makine tarafından okunabilir çıktı
```

| Grup | Göstergeler | Gereken tablolar |
|---|---|---|
| Satış | Net satış, fatura sayısı, aktif ve yeni müşteri, ortalama fatura tutarı, ülke sayısı, iskonto oranı | `sales` |
| Kârlılık | Brüt kâr, brüt marj, katkı marjı (lojistik sonrası) | `product_costs` veya `products.standard_cost_usd`; katkı marjı için `shipments` |
| Bütçe | Bütçe hedefi ve gerçekleşme oranı (kısmi aylar gün oranında) | `budget` |
| Alacak | Dönem sonu açık alacak, vadesi geçmiş oranı, 90+ gün gecikmiş alacak, DSO | `receivables` |
| Yoğunlaşma | İlk 5 müşterinin payı, müşteri HHI | `sales` |

Ayrıca en büyük pazarlar ve müşteriler yıllık değişimleriyle listelenir (`--top` ile sayısı değiştirilebilir).
Eksik tablolara dayanan göstergeler atlanır; nedeni panonun altında not olarak belirtilir. Değişim sütununda
oran göstergeleri puan farkı, diğerleri yüzde değişim olarak verilir ve olumlu/olumsuz yöne göre renklendirilir.

### Tek bir ajan

```bash
# Varsayılan dönem: son 12 tam ay (settings.yaml → default_lookback_months)
export-intel run product_profitability

# Belirli dönem ve filtrelerle
export-intel run product_profitability --start 2026-01-01 --end 2026-06-30 \
    --country Almanya --country Fransa --category "Endüstriyel Vana"

# Ajanın görevini değiştirmek veya bir soru sormak
export-intel run customer_profitability \
    --question "Hangi müşteriler lojistik ve vade maliyetleri sonrası zarar ettiriyor?"

# Ajana özel parametreler (değer JSON olarak yorumlanır)
export-intel run sales_forecast --param horizon_months=12
export-intel run churn_retention --param window_months=3
export-intel run customer_profitability --param annual_financing_rate_pct=9.5
```

### Hazır iş akışı

```bash
export-intel workflow monthly_review --start 2026-11-01 --end 2026-11-30
export-intel workflow quarterly_forecast --param horizon_months=6
export-intel workflow full_analysis
```

### Serbest metin soru

Orkestratör soruyu analiz eder, uygun ajanları ve görevlerini seçer, ajanları çalıştırır ve gerekirse sonuçları
sentezler.

```bash
export-intel ask "Gelecek çeyrekte hangi ürün gruplarında marj baskısı bekleniyor ve neden?"
export-intel ask "Euro %10 değer kaybederse kârlılığımız nasıl etkilenir?" --start 2026-01-01 --end 2026-11-30
export-intel ask "Körfez ülkelerinde büyümek için hangi ürünlerle hangi pazarlara odaklanmalıyız?"
```

### Senaryo simülasyonu için özel senaryolar

`scenario_simulation` ajanı varsayılan olarak 7 senaryo çalıştırır:

- Baz
- EUR ±%10
- Navlun +%25
- Hammadde +%10
- Fiyat +%5 (esneklikli)
- Talep −%15

Kendi senaryolarınızı `scenarios` parametresiyle verebilirsiniz:

```bash
export-intel run scenario_simulation --param 'scenarios=[
  {"scenario_name": "Navlun +%40", "logistics_cost_change_pct": 40},
  {"scenario_name": "GBP -%8 ve talep -%5", "fx_shocks_pct": {"GBP": -8}, "volume_change_pct": -5}
]'
```

### Ortak seçenekler

| Seçenek | Açıklama |
|---|---|
| `--start`, `--end` | Analiz dönemi (`YYYY-AA-GG`). İkisi birlikte verilmelidir. |
| `--country`, `--category`, `--customer` | Filtreler (tekrarlanabilir). |
| `--param anahtar=değer` | Ajanlara ek parametre (tekrarlanabilir). |
| `--config-dir` | Yapılandırma dizini (varsayılan `config`). |
| `--data-dir`, `--reports-dir` | Veri ve rapor dizinlerini geçersiz kılar. |
| `--max-cost` | Bu çalıştırma için tahmini harcama sınırı (USD). |
| `--verbose` | Ayrıntılı günlük (ajan turları, araç çağrıları). |

`run`, `workflow` ve `ask` komutlarının çıkış kodları:

| Kod | Anlamı |
|---|---|
| `0` | Ana sonuç üretildi (uyarı olabilir). |
| `1` | Claude API hatası, sunuculara bağlanılamaması, yarıda kalan çalıştırma veya eksik ana sonuç. |
| `2` | Çalıştırma başlamadı: hatalı seçenek, yapılandırma veya veri. Ajanlar için istek gönderilmedi (`ask` komutunda planlayıcı isteği gönderilmiş olabilir). |
| `130` | Kullanıcı iptal etti (Ctrl+C). |

## Maliyet ve harcama sınırı

Her çalıştırmanın sonunda, `summary.md` ve `run.json` içinde tahmini maliyet gösterilir. Tutar, Claude API'sinin
bildirdiği token sayıları ve yerleşik liste fiyatlarıyla hesaplanır; fatura yerine geçmez. Fiyatlar değişirse veya
anlaşmalı fiyatınız varsa `settings.yaml` → `llm.prices` ile kendi değerlerinizi verin. Fiyatı bilinmeyen bir model
kullanılırsa tutarın eksik olduğu belirtilir.

Varsayılan olarak harcama sınırı **yoktur**. Tek bir çalıştırma için komut satırından, hepsi için
`settings.yaml` → `orchestrator.max_cost_usd` ile koyabilirsiniz:

```bash
export-intel workflow full_analysis --max-cost 10
```

Sınır dolduğunda yeni ajan başlatılmaz; çalışan ajanlar yeni araç çağırmadan, eldeki verilerle raporunu tamamlar.
Bu yüzden gerçekleşen tutar sınırı bir miktar aşabilir. Kesin bir üst sınır için Claude Console'daki harcama
limitini de ayarlayın.

Maliyeti azaltmak için `default_effort` düşürülebilir, ajan bazında daha küçük bir model seçilebilir veya
`full_analysis` yerine konuya özel bir iş akışı çalıştırılabilir. İlk denemeyi tek bir ajanla yapıp maliyeti görmeniz
önerilir.

## Kullanım (Python API)

```python
import asyncio
from datetime import date

from export_intel import AnalysisParams, Orchestrator


async def main() -> None:
    async with Orchestrator.from_config("config") as orchestrator:
        params = AnalysisParams(
            start_date=date(2026, 1, 1),
            end_date=date(2026, 11, 30),
            countries=["Almanya", "Fransa"],
        )

        # 1) Hazır iş akışı
        outcome = await orchestrator.run_workflow("profitability_deep_dive", params)
        print(outcome.final_result().report.executive_summary)

        # 2) Tek ajan
        forecast = await orchestrator.run_agent(
            "sales_forecast",
            params.model_copy(update={"extra": {"horizon_months": 9}}),
        )
        for metric in forecast.final_result().report.metrics:
            print(metric.period, metric.name, metric.value, metric.unit)

        # 3) Serbest metin soru
        answer = await orchestrator.ask("En kârsız 10 müşterimiz kim ve ne yapmalıyız?", params)
        print(answer.plan.reasoning)
        print("Raporlar:", answer.output_dir)


asyncio.run(main())
```

Her çalıştırma bir `RunOutcome` döndürür:

| Alan / metot | İçerik |
|---|---|
| `results` | Ajan adı → `AgentResult` (durum, rapor, araç çağrıları, token kullanımı) |
| `synthesis` | Sentez ajanının sonucu |
| `plan` | Planlayıcının kararı (yalnızca `ask`) |
| `final_result()` | Kullanıcıya gösterilecek ana sonuç |
| `total_usage()` | Toplam token kullanımı ve tahmini maliyet (`cost_usd`) |
| `warnings` | Sonuçları okurken bilinmesi gerekenler (eşleşmeyen filtre, harcama sınırı, atlanan ajan) |
| `interrupted` | Çalıştırma yarıda kaldıysa nedeni, yoksa `None` |
| `output_dir` | Raporların yazıldığı dizin |

## Çıktılar ve rapor arşivi

Her çalıştırma `reports/<run_id>/` altına yazılır:

```text
reports/20261216-093015-a1b2c3/
├── run.json                 # manifesto: tür, parametreler, plan, ajan durumları, token kullanımı, tahmini maliyet
├── summary.md               # yönetici özeti + ajan durum tablosu
└── agents/
    ├── sales_performance.json
    ├── sales_performance.md
    ├── ...
    ├── executive_summary.json
    └── executive_summary.md
```

Ajan raporları çalıştırma sürerken, tamamlandıkça yazılır. Çalıştırma API hatası veya iptal nedeniyle yarıda kalırsa
biten raporlar saklanır, `run.json` içine nedeni yazılır ve `export-intel reports` listesinde "(yarıda)" görünür.

Her ajan raporu şu bölümleri içerir:

| Bölüm | İçerik |
|---|---|
| Başlık ve yönetici özeti | Raporun konusu ve kısa özeti |
| Temel bulgular | Her bulgu, kanıtı ve etki düzeyi |
| Metrikler | Değer, birim ve dönem |
| Öneriler | Öncelik, sorumlu ve beklenen etki |
| Riskler | Belirlenen riskler |
| Veri eksiklikleri | Eksik veya kullanılamayan veriler |
| Güven düzeyi | Raporun güvenilirlik değerlendirmesi |
| Ayrıntılı analiz | Markdown biçiminde tam analiz |

`reports` MCP sunucusu bu arşivi okur. Yönetici Özeti ajanı, önceki dönemin raporunu bulup önerilerin durumunu
ve göstergelerdeki değişimi karşılaştırır.

Arşive komut satırından da bakılabilir: `export-intel reports` son çalıştırmaları (tür, başlık, dönem, tamamlanan
ajan sayısı) listeler; `export-intel reports <run_id>` çalıştırmanın `summary.md` özetini gösterir.

## MCP sunucularını bağımsız çalıştırma

Sunucular varsayılan olarak orkestratör tarafından stdio üzerinden başlatılır. İsterseniz bir sunucuyu ayrı
bir makinede ağ servisi olarak yayınlayıp `mcp_servers.yaml` içinde `transport: http` ile bağlanabilirsiniz:

```bash
export-intel create-token erp.token
python -m export_intel.mcp_servers.erp_server \
    --transport streamable-http --host 0.0.0.0 --port 8101 \
    --auth-token-file erp.token --tls-cert sunucu.crt --tls-key sunucu.key \
    --redact-contact-details --data-dir /srv/export-data
```

İstemci makineye aynı token dosyasını kopyalayıp `bearer_token_file` ile gösterin.

| Seçenek | Açıklama |
|---|---|
| `--auth-token-file` | İstemcilerin `Authorization: Bearer …` başlığıyla göndermesi gereken token'ın dosyası. `127.0.0.1` / `localhost` dışındaki adreslerde zorunludur. |
| `--tls-cert`, `--tls-key` | Sunucuyu doğrudan HTTPS ile yayınlar. Bunun yerine önüne HTTPS sağlayan bir ters vekil sunucu da konabilir. |
| `--allowed-host` | Kabul edilecek `Host` başlığı (tekrarlanabilir). `mcp.sirket.local:*` bir port içeren, `mcp.sirket.local` portsuz (443) istekleri kabul eder. |
| `--redact-contact-details`, `--pseudonymize-sales-reps`, `--pseudonymize-customers` | Gizlilik ayarları. Uzak sunucuya `settings.yaml` üzerinden iletilmez, burada verilir. |
| `--allow-insecure-no-auth` | Token zorunluluğunu kaldırır. Yalnızca kimlik doğrulamayı ters vekil sunucu yapıyorsa kullanın. |

Aynı sunucular MCP destekleyen diğer istemcilere de eklenebilir. Örneğin bir istemcinin MCP yapılandırmasına
şöyle bir girdi eklenebilir:

```json
{
  "mcpServers": {
    "export-finance": {
      "command": "/yol/.venv/bin/python",
      "args": ["-m", "export_intel.mcp_servers.finance_server", "--data-dir", "/yol/data"]
    }
  }
}
```

## Güvenlik ve gizlilik

Ajanlar çalışırken MCP araç sonuçları Claude API'sine gönderilir. Hangi kişisel verilerin gönderileceğini
`settings.yaml` içindeki `privacy` bölümü belirler:

| Ayar | Varsayılan | Etkisi |
|---|---|---|
| `redact_contact_details` | açık | CRM notları gibi serbest metinlerdeki e-posta, telefon ve IBAN'lar `[e-posta]`, `[telefon]`, `[IBAN]` olur. `email`, `phone`, `contact_name`, `tax_id` gibi ek sütunlar hiç gönderilmez. |
| `pseudonymize_sales_reps` | kapalı | Satış temsilcisi adları `Temsilci-1a2b3c4d` biçiminde takma adlara dönüşür. |
| `pseudonymize_customers` | kapalı | Müşteri unvanları `Müşteri <müşteri kimliği>` olur. |

- Veri dosyaları değişmez; hesaplanan rakamlar aynı kalır.
- Aynı ad her zaman aynı takma ada dönüşür, böylece dönemler karşılaştırılabilir. Raporda geçen bir takma adın
  kime ait olduğunu `export-intel pseudonyms` yalnızca kendi bilgisayarınızda gösterir.
- Notların içinde geçen kişi ve firma adları değiştirilmez.

`export-intel security-check` ağ bağlantısı kurmadan yapılandırmayı denetler: dosyaya yazılmış token ve API
anahtarları, uzak sunuculara şifresiz bağlantılar, eksik kimlik doğrulama, herkese açık dosya izinleri ve kapalı
gizlilik ayarları. Hata varsa 1 koduyla çıkar; `--strict` uyarıları da hata sayar, `--json` çıktısı otomasyonda
kullanılabilir.

Alınan önlemlerin tamamı, bilinen sınırlar ve açık bildirimi için [SECURITY.md](SECURITY.md) dosyasına bakın.

## Genişletme

### Yeni ajan eklemek

1. `src/export_intel/agents/` altına bir modül oluşturun:

   ```python
   from export_intel.agents.base import AgentSpec, BaseAgent
   from export_intel.agents.registry import register


   @register
   class PaymentTermsAgent(BaseAgent):
       spec = AgentSpec(
           name="payment_terms",
           display_name="Ödeme Koşulları Analisti",
           role="Ödeme vadelerinin kârlılık ve nakit akışına etkisini analiz eder.",
           description="Vade, peşin iskonto ve akreditif kullanımının marj ve nakit etkisi.",
           mcp_servers=("finance", "crm", "erp"),
           depends_on=("credit_risk",),
           instructions="""
   - `finance__get_payment_behavior` ile ... 
   - ...
   """,
           default_task="Ödeme koşullarının kârlılık ve nakit akışına etkisini analiz et.",
       )
   ```

2. Modülü `src/export_intel/agents/catalog.py` içindeki içe aktarma listesine ekleyin.
3. İsterseniz `config/workflows.yaml` içindeki bir iş akışına ekleyin.

Ajana özel tarih veya parametre bağlamı eklemek için `extra_context(self, request)` metodunu tanımlayabilirsiniz.

### Yeni MCP aracı veya sunucusu eklemek

- **Mevcut sunucuya araç eklemek:** İlgili sunucu modülünde `@mcp.tool()` ile işaretli bir fonksiyon tanımlayın.
  Fonksiyonun tür ipuçları ve docstring'i, ajanların gördüğü araç şemasına ve açıklamasına dönüşür.
- **Yeni sunucu eklemek:** `src/export_intel/mcp_servers/` altında bir `ExportMCPServer` sunucusu oluşturun (`run_server(mcp)`
  ile başlatın). Ardından sunucuyu `config/mcp_servers.yaml` dosyasına ekleyin ve ilgili ajanların
  `mcp_servers` listesine yazın.

## Testler ve geliştirme

```bash
pip install -e ".[dev]"
pytest                          # tüm testler
pytest -m "not integration"     # MCP alt süreçlerini başlatan testler hariç (daha hızlı)
ruff check src tests            # statik kontrol
```

Testler Claude API'sine istek göndermez ve kimlik bilgisi gerektirmez. Örnek veri üreteci her test
oturumunda deterministik bir veri seti oluşturur; model yanıtları ve MCP bağlantıları sahte (fake) nesnelerle
simüle edilir.

| Test dosyası | Kapsam |
|---|---|
| `test_parsing.py` | Tarih, dönem ve sayı yazımları; CSV ayırıcısı ve karakter kodlaması |
| `test_data_layer.py`, `test_validation.py`, `test_sample_data.py` | Veri okuma/normalizasyon, dönem tamlığı, marj hesapları, veri denetimi, örnek veri üreteci |
| `test_mcp_tools.py`, `test_report_store.py`, `test_tool_catalog.py` | 58 MCP aracının tamamı, hesap doğrulamaları, araç şemaları ve ajan talimatlarındaki araç referansları |
| `test_kpi.py` | Gösterge panosu: dönem seçimi, yıllık karşılaştırma, marj, bütçe oranlaması, alacak/DSO, filtreler, eksik tablolar |
| `test_security.py`, `test_privacy.py` | Token doğrulaması, ağa açık adres ve HTTPS kuralları, yapılandırma denetimi, maskeleme ve takma adlar |
| `test_agent_loop.py`, `test_llm.py` | Araç kullanım döngüsü, girdi doğrulama, araç bütçesi, `max_tokens`/reddetme/hata durumları, istek oluşturma |
| `test_api_contract.py` | Gerçek Anthropic SDK'sıyla, sahte bir HTTP sunucusuna karşı istek gövdesi, akış okuma ve hata türleri |
| `test_pricing.py` | Maliyet tahmini ve harcama sınırı |
| `test_orchestrator.py`, `test_scheduling.py`, `test_registry_workflows.py` | Bağımlılık sırası, paralellik sınırı, sentez, planlayıcı, iş akışları |
| `test_cli.py`, `test_config.py`, `test_reporting.py`, `test_schemas.py` | Komut satırı, yapılandırma, Markdown/JSON raporlar ve rapor arşivi |
| `test_mcp_manager.py` | MCP bağlantı yöneticisi: araç listesi, zaman aşımı, hata iletimi |
| `test_mcp_integration.py` | Gerçek MCP sunucularının stdio ve streamable HTTP ile alt süreç olarak başlatılması (`integration` işaretli) |

GitHub Actions ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) her push ve pull request'te Ruff
kontrolünü, Linux'ta Python 3.11–3.14 ve Windows'ta Python 3.12 ile test paketini ve bir CLI duman testini
(örnek veri üretimi, `validate-data --strict`, `kpi`, `pseudonyms`, `security-check`) çalıştırır. Ayrı bir iş, paketi
oluşturup deponun bulunmadığı boş bir dizinde kurar ve `init` ile başlayan ilk kullanımı dener. Kimlik bilgisi
olmadan başlatılan bir analizin anlaşılır bir hatayla durduğu da denetlenir. Bağımlılıklar `pip-audit` ile bilinen
güvenlik açıklarına karşı taranır.

CI gerçek Claude API'sine istek göndermez. Yeni bir sürümü kullanmadan önce örnek veriyle bir ajanı gerçek API ile
çalıştırıp raporu inceleyin (ücretlidir): bilgisayarınızda `export-intel run sales_performance --max-cost 2` ile veya
aşağıdaki iş akışıyla.

### Canlı API testi (ücretli)

[`.github/workflows/canli-test.yml`](.github/workflows/canli-test.yml) örnek veriyi üretir, seçilen ajanı gerçek Claude
API'si ile çalıştırır ve sonucu denetler: ajan tamamlandı mı, veri araçlarını çağırdı mı, raporda bulgu ve metrik var mı.
Yalnızca elle başlatılır; push veya pull request ile çalışmaz.

1. [Claude Console](https://platform.claude.com/) üzerinden bu test için ayrı bir API anahtarı oluşturun. Anahtarı
   [harcama sınırı](https://platform.claude.com/docs/en/manage-claude/workspaces#setting-workspace-limits) olan ayrı bir
   çalışma alanında (workspace) açın; `--max-cost` yalnızca bir tahmine göre durdurur.
2. Depoda **Settings → Secrets and variables → Actions → New repository secret** ile `ANTHROPIC_API_KEY` adıyla ekleyin.
3. **Actions → Canlı API testi (ücretli) → Run workflow** ile ajanı ve harcama sınırını (varsayılan 2 USD) seçip başlatın.

Rapor, tahmini maliyet ve karşılaştırma için gösterge panosu çalıştırmanın özet sayfasında görünür; dosyalar 14 gün
boyunca `canli-rapor` adıyla indirilebilir. Anahtar tanımlı değilse iş, Claude API'sine istek göndermeden durur.

> Depo herkese açıksa bu kayıtları ve raporu herkes görebilir. İş akışı bu yüzden yalnızca sentetik veri kullanır; gerçek
> şirket verisiyle çalışacak şekilde değiştirmeyin.

## Proje yapısı

```text
ihracat-satis-zekasi/
├── .github/workflows/
│   ├── ci.yml                  # GitHub Actions: lint + test matrisi + paket + CLI duman testi
│   └── canli-test.yml          # elle başlatılan, ücretli canlı API testi (örnek veriyle)
├── config/
│   ├── settings.yaml           # şirket, model, orkestratör ve ajan ayarları
│   ├── mcp_servers.yaml        # MCP sunucu tanımları
│   └── workflows.yaml          # hazır iş akışları
├── data/
│   └── README.md               # veri sözlüğü (veri dosyaları depoya eklenmez)
├── src/export_intel/
│   ├── cli.py                  # export-intel komut satırı arayüzü
│   ├── config.py               # YAML yapılandırma modelleri
│   ├── scaffold.py             # varsayılan dosyaları çalışma dizinine yazar (init)
│   ├── llm.py                  # Claude istemcisi (streaming, structured outputs, caching, fallback)
│   ├── pricing.py              # tahmini maliyet ve harcama sınırı
│   ├── schemas.py              # rapor, plan, parametre ve sonuç modelleri
│   ├── sample_data.py          # deterministik sentetik veri seti üreteci (sample-data)
│   ├── kpi.py                  # model çağrısı yapmadan gösterge panosu (kpi)
│   ├── security.py             # adres/token denetimleri ve security-check
│   ├── privacy.py              # maskeleme ve takma adlar (gizlilik modu)
│   ├── agents/
│   │   ├── base.py             # BaseAgent: istem, araç kullanım döngüsü, rapor ayrıştırma
│   │   ├── registry.py         # ajan kayıt defteri
│   │   ├── catalog.py          # yerleşik 20 ajanın listesi
│   │   └── *.py                # uzman ajanlar
│   ├── orchestrator/
│   │   ├── orchestrator.py     # run_agent / run_workflow / ask
│   │   ├── preflight.py        # ajanlar başlamadan önceki veri denetimi
│   │   ├── planner.py          # soru → ajan planı
│   │   └── scheduling.py       # bağımlılık sırası ve paralel seviyeler
│   ├── mcp_client/
│   │   └── manager.py          # MCP bağlantı yöneticisi (stdio + streamable HTTP)
│   ├── mcp_servers/            # 10 özel MCP sunucusu
│   ├── data/                   # veri deposu, şema, yazım kuralları, filtreler, marj hesapları, veri denetimi
│   └── reporting/              # Markdown/JSON rapor yazıcı ve rapor arşivi okuyucu
├── tests/                      # pytest test paketi (sahte Claude/MCP + örnek veri)
├── CHANGELOG.md
├── SECURITY.md                 # açık bildirimi, veri akışı, bilinen sınırlar
├── pyproject.toml
└── requirements.txt
```

## Notlar

- Ajan raporları, veri setindeki kayıtlara ve modelin yorumuna dayanır. Mevzuat, teşvik ve kur korunması
  gibi konulardaki öneriler karar desteği amaçlıdır; uygulama öncesinde ilgili uzmanlarla teyit edilmelidir.
- `sample-data` ile üretilen veriler sentetiktir ve yalnızca deneme amaçlıdır; mevzuat ve teşvik tablolarındaki
  değerler gerçek oranları yansıtmaz.
- Model ve efor seviyesi, maliyet ile analiz derinliği arasındaki dengeyi belirler.
  Kapsamlı iş akışlarında (`full_analysis`) çok sayıda model isteği yapılır; bkz.
  [Maliyet ve harcama sınırı](#maliyet-ve-harcama-sınırı).
