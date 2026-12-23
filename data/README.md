# Veri Sözlüğü

Bu dizin, ajanların MCP sunucuları üzerinden eriştiği şirket verilerini içerir. Gerçek veri dosyaları
`.gitignore` ile depo dışında tutulur; yalnızca bu açıklama dosyası depoda yer alır.

Bu sözlüğe uygun, tüm tabloları içeren sentetik bir örnek veri seti üretmek ve verilerinizi denetlemek için:

```bash
export-intel sample-data --output data      # örnek veri (csv; --format parquet|xlsx da desteklenir)
export-intel validate-data --data-dir data  # şema, tür, tekrar, referans ve kapsam denetimi
```

Kendi verilerinizi hazırlarken örnek dosyaları şablon olarak kullanabilirsiniz. `validate-data`, aşağıdaki
zorunlu sütunları, birincil anahtar tekrarlarını (ör. aynı `customer_id` iki kez) ve tablolar arası
referansları (ör. `sales.customer_id` → `customers.customer_id`) kontrol eder.

## Genel kurallar

- Her tablo `<tablo_adı>.parquet`, `<tablo_adı>.csv` veya `<tablo_adı>.xlsx` olarak aranır (bu öncelik sırasıyla).
  Excel dosyalarında ilk sayfa okunur; ilk satır sütun adlarıdır.
- Sütun adları küçük harf ve alt çizgi ile yazılır. **Zorunlu** sütunlar eksikse tablo yüklenmez; **isteğe bağlı**
  sütunlar mevcutsa ilgili analizler zenginleşir.
- Tablolar arası eşleştirmede kullanılan kimlik ve kod sütunları (ör. `customer_id`, `product_id`, `invoice_id`,
  `hs_code`, `hs_code_prefix`) CSV ve Excel dosyalarından metin olarak okunur; baştaki sıfırlar korunur
  (`080222` ≠ `80222`). Aynı kodu tüm tablolarda aynı yazımla kullanın.
- Adı `_usd` ile biten sütunlar USD tutardır. Raporlama para birimi yalnızca USD olabilir; başka para birimindeki
  tutarları dosyaya yazmadan önce çevirin.
- Ülke, kategori ve müşteri filtreleri büyük/küçük harfe ve Türkçe `i/ı` farkına duyarsızdır (`italya`, `İTALYA` ile
  eşleşir). Raporlarda ise her yazım ayrı satır olur; aynı ülke için tüm tablolarda aynı yazımı kullanın.
- Filtrelenmek istenen sütun veride yoksa (ör. ürün kataloğunda `status`) araç, filtreyi yok saymak yerine hata verir.
- Tablo eksikse yalnızca o tabloya dayanan araçlar "veri yok" yanıtı döner; ajanlar bunu raporlarındaki
  `data_gaps` alanında belirtir.

### Tarih, sayı ve CSV yazımı

En güvenli yazım: UTF-8 CSV veya Excel, `YYYY-AA-GG` tarih, binlik ayırıcısız sayı (`1234.56`). ERP ve Excel çıktılarındaki
yaygın yazımlar da okunur:

| Konu | Kabul edilen yazımlar |
|---|---|
| CSV ayırıcısı | `,` `;` sekme veya `\|`; başlık satırından bulunur |
| Karakter kodlaması | UTF-8 (BOM'lu veya BOM'suz), UTF-16, Windows-1254 |
| Tarih | `2026-03-05`, `20260305`, `05.03.2026`, `05/03/2026`, `5 Mart 2026` |
| Dönem (`period`) | `2026-03`, `202603`, `03.2026`, `Mart 2026` |
| Sayı | `1234.56`, `1234,56`, `1.234,56`, `1,234.56` |

- Yılı sonda olan tarihler **gün önce** okunur (`05/03/2026` → 5 Mart). Sütunda `03/25/2026` gibi ancak ay önce
  okunabilecek değerler varsa sütunun tamamı ve dosyanın hangi sırayla yazıldığı anlaşılamayan diğer tarih sütunları
  ay önce okunur. Kullanılan sıra `validate-data` çıktısında yazar.
- Ondalık ayırıcı, dosyadaki kesin değerlerden (`10,5` veya `1.234,56`) anlaşılır. Kanıt yoksa veya çelişkiliyse
  `1.234` gibi iki türlü okunabilen değerler en olası yazımla okunur; `validate-data`, `kpi` ve ajan çalıştırmaları
  bunu uyarı olarak gösterir. Uyarı görürseniz dosyayı binlik ayırıcı olmadan yeniden dışa aktarın.
- Para birimi simgesi içeren tutarlar (`1.250 €`) okunmaz ve boş kabul edilir; simgeyi ayrı `currency` sütununda verin.
- Okunamayan değerler tahmin edilmez: boş kabul edilir ve `validate-data` tarafından örnekleriyle listelenir.

## Tablolar

| Tablo | Açıklama | Kullanan MCP sunucuları |
|---|---|---|
| `sales` | Fatura satırı düzeyinde ihracat satışları | erp, finance, crm, fx, analytics, market, trade |
| `products` | Ürün kataloğu | erp, finance, trade, inventory |
| `product_costs` | Aylık ürün birim maliyetleri | finance, analytics |
| `customers` | Müşteri ana verisi | crm, finance, erp |
| `receivables` | Fatura bazında alacaklar ve tahsilatlar | finance, crm, fx |
| `budget` | Aylık satış bütçesi / hedefleri | finance |
| `opportunities` | CRM satış fırsatları (huni) | crm |
| `activities` | CRM müşteri etkileşimleri | crm |
| `shipments` | Sevkiyatlar ve lojistik maliyetleri | logistics, finance, analytics |
| `fx_rates` | Günlük döviz kurları | fx |
| `tariffs` | Hedef ülke gümrük vergisi oranları | trade |
| `trade_agreements` | Serbest / tercihli ticaret anlaşmaları | trade |
| `trade_restrictions` | Yaptırımlar, lisans gereklilikleri, anti-damping vb. | trade |
| `export_incentives` | İhracat teşvik ve destek programları | trade |
| `competitor_prices` | Rakip fiyat gözlemleri | market |
| `market_data` | Ülke × kategori pazar büyüklüğü ve büyüme | market |
| `inventory` | Depo bazında stok anlık görüntüleri | inventory |
| `production_capacity` | Aylık üretim kapasitesi ve planı | inventory |

---

### `sales`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `invoice_id` | metin | ✔ | Fatura numarası |
| `invoice_date` | tarih | ✔ | Fatura tarihi |
| `customer_id` | metin | ✔ | Müşteri kimliği (`customers.customer_id`) |
| `product_id` | metin | ✔ | Ürün kimliği (`products.product_id`) |
| `country` | metin | ✔ | Varış / müşteri ülkesi |
| `quantity` | sayı | ✔ | Satılan miktar (ürün birimi) |
| `net_amount_usd` | sayı | ✔ | İskonto sonrası net satış tutarı (USD) |
| `order_id` | metin | | Sipariş numarası |
| `region` | metin | | Bölge (ör. Batı Avrupa, MENA) |
| `currency` | metin | | Fatura para birimi (ISO 4217: EUR, USD, GBP…) |
| `unit_price` | sayı | | Fatura para biriminde birim fiyat |
| `net_amount` | sayı | | Fatura para biriminde net tutar (kur etkisi analizi için gerekli) |
| `discount_usd` | sayı | | Uygulanan iskonto tutarı (USD) |
| `fx_rate_to_usd` | sayı | | Fatura tarihindeki kur (1 birim döviz = X USD) |
| `channel` | metin | | Satış kanalı (distribütör, doğrudan, e-ihracat…) |
| `sales_rep` | metin | | Satış temsilcisi |
| `incoterm` | metin | | Teslim şekli (EXW, FOB, CIF, DAP…) |

### `products`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `product_id` | metin | ✔ | Ürün kimliği |
| `product_name` | metin | ✔ | Ürün adı |
| `product_category` | metin | ✔ | Ürün kategorisi |
| `hs_code` | metin | | GTİP / HS kodu (en az 6 hane) |
| `unit_weight_kg` | sayı | | Birim ağırlık (kg) |
| `list_price_usd` | sayı | | Liste fiyatı (USD) — fiyat gerçekleşmesi analizi için |
| `standard_cost_usd` | sayı | | Standart birim maliyet (aylık maliyet yoksa kullanılır) |
| `launch_date` | tarih | | Piyasaya çıkış tarihi |
| `status` | metin | | aktif / pasif |

### `product_costs`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `product_id` | metin | ✔ | Ürün kimliği |
| `period` | dönem | ✔ | Maliyet dönemi (`YYYY-AA`) |
| `unit_cost_usd` | sayı | ✔ | Toplam birim üretim maliyeti (USD) |
| `raw_material_cost_usd` | sayı | | Hammadde maliyeti |
| `labor_cost_usd` | sayı | | İşçilik maliyeti |
| `overhead_cost_usd` | sayı | | Genel üretim giderleri |
| `packaging_cost_usd` | sayı | | Ambalaj maliyeti |

Bir satış satırının maliyeti sırasıyla şunlardan bulunur: fatura ayına ait `unit_cost_usd`,
`products.standard_cost_usd`, ürünün fatura ayından önceki son `unit_cost_usd` değeri. Hiçbiri yoksa satır marj hesabına
girmez.

### `customers`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `customer_id` | metin | ✔ | Müşteri kimliği |
| `customer_name` | metin | ✔ | Müşteri unvanı |
| `country` | metin | ✔ | Müşteri ülkesi |
| `segment` | metin | | Ticari segment (stratejik, büyüme, standart…) |
| `customer_type` | metin | | Distribütör, perakendeci, üretici vb. |
| `credit_limit_usd` | sayı | | Kredi limiti (USD) |
| `payment_terms_days` | sayı | | Ödeme vadesi (gün) |
| `first_order_date` | tarih | | İlk sipariş tarihi |
| `status` | metin | | aktif / pasif |

### `receivables`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `invoice_id` | metin | ✔ | Fatura numarası |
| `customer_id` | metin | ✔ | Müşteri kimliği |
| `invoice_date` | tarih | ✔ | Fatura tarihi |
| `due_date` | tarih | ✔ | Vade tarihi |
| `amount_usd` | sayı | ✔ | Fatura tutarı (USD) |
| `currency` | metin | | Alacak para birimi |
| `amount` | sayı | | Alacak para biriminde tutar |
| `paid_date` | tarih | | Tahsilat tarihi (boş = açık) |
| `paid_amount_usd` | sayı | | Tahsil edilen tutar (USD) |

Açık bakiye şöyle hesaplanır:

| `paid_date` | `paid_amount_usd` | Yorum |
|---|---|---|
| dolu | boş | Faturanın tamamı o tarihte tahsil edilmiştir |
| dolu | dolu | Yazan tutar tahsil edilmiştir; kalanı açıktır |
| boş | dolu | Tarihi yazılmamış kısmi tahsilat; açık bakiyeden düşülür |
| boş | boş | Fatura açıktır |

Vade tarihi olmayan açık alacaklar yaşlandırmada "Vade tarihi yok" satırında ayrıca gösterilir.

### `budget`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `period` | dönem | ✔ | Bütçe ayı |
| `target_revenue_usd` | sayı | ✔ | Hedef ciro (USD) |
| `country` | metin | | Ülke kırılımı (boşsa toplam) |
| `product_category` | metin | | Kategori kırılımı (boşsa toplam) |
| `target_quantity` | sayı | | Hedef miktar |
| `target_margin_pct` | sayı | | Hedef brüt marj (%) |

### `opportunities`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `opportunity_id` | metin | ✔ | Fırsat kimliği |
| `customer_id` | metin | ✔ | Müşteri kimliği (aday müşteriler için de kullanılabilir) |
| `stage` | metin | ✔ | Aşama (teklif, müzakere, kazanıldı, kaybedildi…) |
| `expected_value_usd` | sayı | ✔ | Beklenen fırsat değeri (USD) |
| `probability` | sayı | | Kazanma olasılığı (0-1 veya 0-100) |
| `expected_close_date` | tarih | | Beklenen kapanış tarihi |
| `created_date` | tarih | | Oluşturulma tarihi |
| `product_id` / `product_category` | metin | | İlgili ürün / kategori |
| `country` | metin | | Fırsat ülkesi |
| `status` | metin | | açık / kazanıldı / kaybedildi |

### `activities`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `activity_id` | metin | ✔ | Aktivite kimliği |
| `customer_id` | metin | ✔ | Müşteri kimliği |
| `activity_date` | tarih | ✔ | Tarih |
| `activity_type` | metin | ✔ | ziyaret, toplantı, teklif, şikâyet, fuar… |
| `notes` | metin | | Kısa not |

### `shipments`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `shipment_id` | metin | ✔ | Sevkiyat kimliği |
| `invoice_id` | metin | ✔ | İlgili fatura (lojistik maliyeti fatura satırlarına bu anahtarla dağıtılır) |
| `ship_date` | tarih | ✔ | Yükleme tarihi |
| `destination_country` | metin | ✔ | Varış ülkesi |
| `freight_cost_usd` | sayı | ✔ | Navlun maliyeti (USD) |
| `insurance_cost_usd` | sayı | | Sigorta maliyeti |
| `customs_cost_usd` | sayı | | Gümrük / müşavirlik maliyeti |
| `other_cost_usd` | sayı | | Diğer lojistik maliyetleri |
| `transport_mode` | metin | | deniz, kara, hava, demiryolu, intermodal |
| `carrier` | metin | | Taşıyıcı / forwarder |
| `incoterm` | metin | | Teslim şekli |
| `origin_port` / `destination_port` | metin | | Çıkış / varış limanı |
| `weight_kg` | sayı | | Brüt ağırlık |
| `container_count` | sayı | | Konteyner adedi |
| `planned_delivery_date` | tarih | | Planlanan teslim tarihi |
| `delivery_date` | tarih | | Gerçekleşen teslim tarihi |

### `fx_rates`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `date` | tarih | ✔ | Kur tarihi |
| `currency` | metin | ✔ | Para birimi (EUR, GBP, TRY…) |
| `rate_to_usd` | sayı | ✔ | 1 birim döviz = X USD (EUR için yaklaşık 1'in üzerinde, TRY için 1'in çok altında) |

### `tariffs`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `hs_code` | metin | ✔ | GTİP / HS kodu (6 hane ile eşleştirilir) |
| `destination_country` | metin | ✔ | Varış ülkesi |
| `mfn_rate_pct` | sayı | ✔ | En çok kayrılan ülke (MFN) gümrük vergisi (%) |
| `preferential_rate_pct` | sayı | | Tercihli (STA) oran (%) |
| `agreement_name` | metin | | Tercihli oranın dayandığı anlaşma |
| `effective_date` | tarih | | Yürürlük tarihi |

### `trade_agreements`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `country` | metin | ✔ | Ortak ülke |
| `agreement_name` | metin | ✔ | Anlaşma adı |
| `status` | metin | ✔ | yürürlükte / müzakerede / askıda |
| `effective_date` | tarih | | Yürürlük tarihi |
| `origin_document` | metin | | Gerekli menşe belgesi (EUR.1, A.TR, menşe beyanı…) |

### `trade_restrictions`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `country` | metin | ✔ | Ülke |
| `restriction_type` | metin | ✔ | yaptırım, lisans, anti-damping, kota, teknik düzenleme… |
| `description` | metin | ✔ | Açıklama |
| `hs_code_prefix` | metin | | Etkilenen GTİP öneki (boş = tüm ürünler) |
| `effective_date` | tarih | | Yürürlük tarihi |

### `export_incentives`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `program_id` | metin | ✔ | Program kimliği |
| `program_name` | metin | ✔ | Program adı |
| `description` | metin | ✔ | Açıklama |
| `category` | metin | | pazara giriş, fuar, tanıtım, finansman, sigorta… |
| `provider` | metin | | Destek veren kurum |
| `eligibility` | metin | | Uygunluk koşulları |
| `benefit` | metin | | Destek oranı / kapsamı |
| `max_amount_usd` | sayı | | Üst limit (USD) |
| `valid_until` | tarih | | Geçerlilik sonu |

### `competitor_prices`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `date` | tarih | ✔ | Gözlem tarihi |
| `competitor` | metin | ✔ | Rakip firma |
| `country` | metin | ✔ | Pazar |
| `product_category` | metin | ✔ | Ürün kategorisi |
| `price_usd` | sayı | ✔ | Gözlenen birim fiyat (USD) |
| `product_id` | metin | | Eşdeğer ürünümüz (varsa) |

### `market_data`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `year` | sayı | ✔ | Yıl |
| `country` | metin | ✔ | Pazar |
| `product_category` | metin | ✔ | Ürün kategorisi |
| `market_size_usd` | sayı | ✔ | Pazar büyüklüğü (USD) |
| `market_growth_pct` | sayı | | Yıllık pazar büyümesi (%) |
| `import_value_usd` | sayı | | Toplam ithalat değeri (USD) |

### `inventory`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `snapshot_date` | tarih | ✔ | Stok tarihi |
| `product_id` | metin | ✔ | Ürün kimliği |
| `on_hand_qty` | sayı | ✔ | Eldeki miktar |
| `warehouse` | metin | | Depo |
| `reserved_qty` | sayı | | Rezerve miktar |
| `in_transit_qty` | sayı | | Yoldaki miktar |
| `reorder_point` | sayı | | Yeniden sipariş noktası |
| `safety_stock` | sayı | | Emniyet stoğu |

Her depo için en son `snapshot_date` tarihli kayıtlar kullanılır. Bu yüzden her anlık görüntü, deponun stoktaki bütün
ürünlerini içermelidir; son görüntüde bulunmayan ürünün o depoda stoğu yok sayılır. Yalnızca değişen ürünleri içeren
dosyalar stoğu eksik gösterir. Aynı gün içinde birden fazla görüntü varsa ürünün en son saatteki kaydı kullanılır.

### `production_capacity`

| Sütun | Tür | Zorunlu | Açıklama |
|---|---|---|---|
| `period` | dönem | ✔ | Ay |
| `product_id` | metin | ✔ | Ürün kimliği (veya üretim hattı ürünü) |
| `capacity_units` | sayı | ✔ | Aylık azami kapasite |
| `planned_units` | sayı | | Planlanan üretim |
| `actual_units` | sayı | | Gerçekleşen üretim |
