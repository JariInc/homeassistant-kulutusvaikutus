# Kulutusvaikutus – Home Assistant -integraatio

**English summary.** Home Assistant custom integration that calculates the Finnish electricity-contract *kulutusvaikutus* in real time and exposes it as sensors. The rest of this document is in Finnish.

## Mikä tämä on

Kulutusvaikutteisessa sähkösopimuksessa (ns. hybridisopimus) kiinteään perushintaan lisätään tai siitä vähennetään kuukausittainen *kulutusvaikutus*, joka määräytyy kulutuksen ajoituksen perusteella. Tämä integraatio laskee kulutusvaikutuksen reaaliajassa ja tarjoaa apusensoreita kulutuksen optimointiin:

- **Kulutusvaikutus** = `oma kulutuspainotettu keskihinta − pörssisähkön keskihinta` (`€/kWh`). Laskutuskausi on aina täysi kalenterikuukausi Suomen aikaa ja nollautuu kuun 1. päivänä.
- **Kuluva päivä ja kuukausi:** kulutusvaikutus ja painotettu keskihinta lasketaan aina sekä kuluvalle päivälle että kuluvalle kalenterikuukaudelle.
- **Liukuvat tarkastelujaksot:** näiden rinnalle voi valita viimeiset 7, 14, 30 ja 60 vuorokautta.
- **Halvan sähkön ilmaisin:** kertoo reaaliajassa, alittaako nykyinen pörssihinta valitun vertailujakson painotetun keskihinnan – toisin sanoen, laskeeko sähkön käyttö juuri nyt omaa keskihintaasi.

### Kulutusvaikutteisia sähkösopimuksia

Kulutusvaikutteisia sähkösopimuksia ovat esim:

- Fortum Duo
- Helen Välkkysähkö
- Oomi Jousto

Tarkempi hintavertailu ja lisää vaihtoehtoja löytyy sivulta [sahko.oik.ee](https://sahko.oik.ee/fi).

## Asennus

Voit asentaa integraation [Home Assistant Marketplacen](https://www.home-assistant.io/integrations/marketplace/) kautta:

1. Avaa **Asetukset → Marketplace**.
2. Valitse **Lisää linkistä** (*Add from link*) ja liitä osoitteeksi `https://github.com/JariInc/homeassistant-kulutusvaikutus`. Oman repositorion lisääminen pyytää ensin yhdistämään GitHub-tilin.
3. Asenna *Kulutusvaikutus* listauksesta (*Install*).
4. Käynnistä Home Assistant uudelleen, jos Home Assistant pyytää sitä.

Vaatimukset: Home Assistant 2026.12 tai uudempi.

## Käyttöönotto

Avaa *Asetukset → Laitteet ja palvelut → Lisää integraatio* ja hae *Kulutusvaikutus*.

| Asetus | Kuvaus | Oletus |
|---|---|---|
| Pörssihinnan lähde | `sahkotin.fi` (maksuton rajapinta ei-kaupalliseen käyttöön, Nord Pool -hinnat) tai oma Home Assistant -sensori (`€/kWh`) | `sahkotin.fi` |
| Pörssihintasensori | Oma hintasensori (`€/kWh`); pakollinen, kun lähteeksi on valittu sensori | – |
| Kulutussensori | Kumulatiivinen energiamittari (`kWh` / `Wh`, `device_class: energy`) | – |
| Hinnan tarkkuus | Tuntihinta tai varttihinta (15 min) | Tuntihinta |
| Hinnan yksikkö | Näyttääkö hintasensorit arvot euroina (`€/kWh`) vai sentteinä (`c/kWh`) kilowattitunnilta; sama yksikkö koskee myös anturien hintatietoja | `€/kWh` |
| Hinnat sisältävät ALV:n | Lisää `sahkotin.fi`-hintoihin 25,5 %:n arvonlisäveron, jolloin luvut vastaavat kuluttajan sähkölaskua | Kyllä |
| Lisäjaksot | Kuluvan kuukauden lisäksi luotavat tarkastelujaksot (7 / 14 / 30 / 60 päivää) | 30 päivää |
| Halvan sähkön vertailujakso | Kuluva kuukausi tai jokin valituista lisäjaksoista | Kuluva kuukausi |
| Päivityksen liipaisin | Milloin arvot lasketaan uudelleen: `realtime` (jokaisella mittarin päivityksellä, enintään kerran sekunnissa), `1 Wh`, `10 Wh`, `100 Wh`, `1 kWh` (kun mittarilukema on muuttunut vähintään sen verran) tai `price_period` (vain hintajakson vaihtuessa). Hintajakson vaihtuessa arvot päivittyvät aina | `10 Wh` |
| Tehollinen hinta | Luo kuluvalle kuukaudelle tehollisen hinnan anturin: sopimuksen perushinta + kulutusvaikutus | Ei käytössä |
| Sopimuksen perushinta | Sopimuksen perushinta (*perushinta*) sentteinä kilowattitunnilta, esim. `7,99`; pakollinen, kun tehollinen hinta on käytössä | – |

Hinnan tarkkuutta, ALV-valintaa, lisäjaksoja, vertailujaksoa, päivityksen liipaisinta, tehollista hintaa ja perushintaa voi muuttaa jälkikäteen integraation asetuksista (*Määritä*). Hintalähteen tai kulutussensorin vaihtaminen edellyttää integraation poistamista ja lisäämistä uudelleen.

## Anturit

Entiteettitunnukset (`entity_id`) muodostetaan englanniksi, ja näyttönimet määräytyvät Home Assistantin kieliasetuksen mukaan.

| Entiteetti | Kuvaus |
|---|---|
| `sensor.kulutusvaikutus_consumption_effect_<jakso>` | Jakson kulutusvaikutus (`€/kWh` tai `c/kWh`); tila on `unknown`, kunnes jaksolla on kulutusta |
| `sensor.kulutusvaikutus_weighted_average_price_<jakso>` | Jakson kulutuspainotettu keskihinta (`€/kWh` tai `c/kWh`) |
| `sensor.kulutusvaikutus_effective_price_current_month` | Tehollinen hinta (`€/kWh` tai `c/kWh`): sopimuksen perushinta + kuluvan kuukauden kulutusvaikutus. Vain kun *Tehollinen hinta* on valittu asetuksista |
| `sensor.kulutusvaikutus_cheap_electricity_ratio` | Sähkön edullisuussuhde `0–1`: `0`, kun nykyhinta on vähintään vertailujakson keskihinnan verran, ja `1`, kun hinta alittaa keskihinnan vähintään sen itseisarvon verran (positiivisella keskihinnalla `≤ 0 €/kWh`) |
| `binary_sensor.kulutusvaikutus_cheap_electricity` | Halpa sähkö: päällä (`on`), kun nykyhinta alittaa vertailujakson painotetun keskihinnan |

`<jakso>` on `current_day` (kuluva päivä), `current_month` (kuluva kuukausi), `last_7_days`, `last_14_days`, `last_30_days` tai `last_60_days`. Kuluva päivä ja kuluva kuukausi ovat aina mukana; 7/14/30/60 päivän jaksot valitaan asetuksista. Kun jakson valinnan poistaa, sen anturit poistetaan käytöstä (integraation poistamana), ja valinta palauttaa samat anturit entiselleen. Itse poistettu anturi pysyy poissa käytöstä.

Lisäattribuutit:
- **Jaksoanturit:** `period_start`, `period_end`, `period_kwh`, `intervals`, `resolution`, `vat_included`, `price_source`, `last_update`.
- **Kuluvan kuukauden anturit:** yllä mainittujen lisäksi edellisen päättyneen kuukauden luvut sähkölaskun tarkistamista varten: `previous_month`, `previous_month_effect`, `previous_month_weighted_average_price`, `previous_month_kwh`.
- **Tehollisen hinnan anturi:** `base_price` (sopimuksen perushinta näyttöyksikössä) sekä muut jaksoanturin tiedot.
- **Halvan sähkön anturit:** `current_price`, `weighted_average` (sekä binäärianturilla `tracking_period`) ja yhteiset metatiedot, joihin kuuluu `price_unit`.

Laskuesimerkit laitekohtaisesta osuudesta ja vertailusta pörssisähkösopimukseen: [Käyttötapauksia](#käyttötapauksia).

## Laskentaperiaatteet

- **Jaksotus:** kun tunti- tai varttijakso päättyy, sen hinta ja kulutus summataan kyseisen vuorokauden lukuihin. Kulutus saadaan energiamittarin jakson loppu- ja alkulukeman erotuksesta. Kuluva jakso näkyy luvuissa alustavana koko ajan: arvot päivittyvät valitun liipaisimen mukaan ja hintajakson vaihtuessa aina, ja jakson päättyessä alustava rivi korvautuu lopullisella. Yksinkertaisessa keskihinnassa kuluvan jakson hinta painotetaan kuluneella osuudella jaksosta, joten arvo ei hyppää hintajakson vaihtuessa.
- **Tallennus ja uudelleenkäynnistys:** päiväkohtaiset summat tallennetaan Home Assistantin omaan tallennustilaan (`.storage`), joten laskenta jatkuu uudelleenkäynnistyksen jälkeen siitä, mihin se jäi.
- **Ei takautuvaa täydennystä:** uudessa asennuksessa laskenta alkaa käyttöönottohetkestä – kuluvan kuukauden aiempia päiviä ei haeta takautuvasti Home Assistantin historiasta (`recorder`) tai tilastoista.
- **Aikavyöhyke ja kesäaika:** kuukausirajat ja hintajaksot määräytyvät Suomen ajan (`Europe/Helsinki`) mukaan. Kellonsiirtopäivinä vuorokaudessa on 23 tai 25 tuntia.
- **Nollakulutus ja puuttuvat tiedot:** jaksot, joissa kulutus on nolla, lasketaan mukaan pörssisähkön keskihintaan, mutta ne eivät vaikuta kulutuspainotettuun keskihintaan. Jos mittarilukema tai hintatieto puuttuu, jakso ohitetaan ja lokiin kirjataan kertaalleen varoitus.
- **Tehollinen hinta:** valinnainen anturi, joka lisää sopimuksen perushinnan (*perushinta*) kulutusvaikutukseen: `tehollinen hinta = perushinta + kulutusvaikutus`. Perushinta syötetään sentteinä kilowattitunnilta sellaisenaan kuin sopimuksessa lukee, eikä siihen lisätä ALV:ta eikä siihen sovelleta hintalähdettä. Anturi luodaan vain kuluvalle kuukaudelle eli laskutusjaksolle.
- **Hintojen haku ja vikasietoisuus:** seuraavan vuorokauden hinnat haetaan `sahkotin.fi`-palvelusta päivittäin klo 15 Suomen aikaa sekä tarvittaessa puuttuvilta jaksoilta. Jos haku epäonnistuu, käytetään välimuistissa olevia hintoja ja hakua yritetään uudelleen kasvavin välein (30 s → enintään 15 min). Samalla hinnan tarkkuudella ja ALV-asetuksella toimivat integraatiot käyttävät yhteistä hintavälimuistia, joten useampi asennus ei hae samoja hintoja moneen kertaan.

## Käyttötapauksia

Merkinnät: `K` = jakson kulutus (kWh), `W` = kulutuspainotettu keskihinta, `A` = pörssisähkön yksinkertainen keskihinta ja `E = W − A` = kulutusvaikutus. Integraatio ei julkaise `A`:ta omana anturina, mutta `A = W − E` (molemmat samasta jaksosta ja samassa yksikössä).

### Yksittäisen laitteen osuus kulutusvaikutuksesta

Jakson kulutusvaikutus jakautuu laitteiden kesken täsmälleen niiden kWh-osuuksien suhteessa. Jaetaan kulutus laitteeseen (`K_d`) ja muuhun kulutukseen (`K_o`, `K = K_d + K_o`):

```text
E = Σ(pᵢkᵢ)/K − A = (Σ(pᵢk_d,i) + Σ(pᵢk_o,i))/K − A
  = (K_d/K)·(W_d − A) + (K_o/K)·(W_o − A) = (K_d/K)·E_d + (K_o/K)·E_o
```

Kertominen kWh-osuudella riittää, koska `E` on kulutuksen suhteen lineaarinen eikä `A` riipu kulutuksesta lainkaan. Laitteen osuus kokonaiskulutusvaikutuksesta on siis `E_d · K_d / K` (€/kWh) ja euroina **`E_d · K_d`**; euro-osuudet summautuvat täsmälleen (`E·K = Σ E_d·K_d`).

**Tarkka tapa ilman uutta koodia:** lisää integraatio **toisen kerran** samalla hintalähteellä, ALV-asetuksella ja hinnan tarkkuudella ja valitse sen kulutussensoriksi laitteen oma energiamittari. Toinen lisäys laskee laitteelle suoraan `E_d`:n ja `W_d`:n; samalla kokoonpanolla lisäykset jakavat yhden hintavälimuistin. Laitenimen takia toisen lisäyksen entiteettitunnukset saavat `_2`-päätteen (nimeä ne tarvittaessa uudelleen kohdassa *Asetukset → Laitteet ja palvelut → Anturit*). Alla oleva esimerkki olettaa hinnan yksiköksi `€/kWh`.

```yaml
template:
  - sensor:
      - name: "Laitteen osuus kulutusvaikutuksesta"
        unique_id: laite_osuus_kulutusvaikutuksesta
        unit_of_measurement: "€/kWh"
        state: >
          {% set e = states('sensor.kulutusvaikutus_consumption_effect_current_month_2') | float(0) %}
          {% set kd = state_attr('sensor.kulutusvaikutus_weighted_average_price_current_month_2', 'period_kwh') | float(0) %}
          {% set k = state_attr('sensor.kulutusvaikutus_weighted_average_price_current_month', 'period_kwh') | float(0) %}
          {{ (e * kd / k) | round(5) if k > 0 else 0 }}
      - name: "Laitteen kulutusvaikutus euroina"
        unique_id: laite_kulutusvaikutus_euroina
        unit_of_measurement: "EUR"
        state: >
          {% set e = states('sensor.kulutusvaikutus_consumption_effect_current_month_2') | float(0) %}
          {% set kd = state_attr('sensor.kulutusvaikutus_weighted_average_price_current_month_2', 'period_kwh') | float(0) %}
          {{ (e * kd) | round(2) }}
```

Kuluvan päivän luku: vaihda `current_month` → `current_day`. Päättyneen kuukauden tarkistus laskulle: käytä laitelisäyksen kuukausianturin attribuutteja `previous_month_effect` ja `previous_month_kwh` samaan tapaan.

**Esimerkki** (kuukausi, `K = 900 kWh`, `E = −0,80 c/kWh`):

| Erä | kWh | `E_d` | Osuus (`€/kWh`) | Euroina |
|---|---|---|---|---|
| Ilmalämpöpumppu | 200 | −3,00 c/kWh | −0,00667 | −6,00 € |
| Muu kulutus | 700 | −0,17 c/kWh | −0,00133 | −1,20 € |
| Yhteensä | 900 | −0,80 c/kWh | −0,00800 | −7,20 € |

**Varoitukset:**
- Laitteella pitää olla oma kumulatiivinen energiamittari (`kWh`/`Wh`, `device_class: energy`), ja sen kulutuksen on oltava kokonaismittarin kulutuksen osajoukko – päällekkäinen mittaus laskee saman kWh:n kahdesti.
- Molemmilla lisäyksillä sama hinnan tarkkuus ja ALV-asetus, muuten `A` ja `W` eivät ole vertailukelpoisia.
- Ei takautuvaa täydennystä: kesken kuukautta tehty toinen lisäys kattaa vähemmän jaksoja, joten perusta lisäykset samana päivänä tai katso lukuja vasta seuraavasta täydestä kuukaudesta.
- Jos hinnan yksikkö on `c/kWh`, myös laitekohtaiset luvut ovat sentteinä: vaihda mallipohjan `unit_of_measurement` ja jaa eurosumma sadalla.

### Vertailu pörssisähkösopimukseen

Merkitään lisäksi `b` = hybridisopimuksen perushinta ja `m` = pörssisopimuksen marginaali:

```text
hybridi:  (b + E) · K                     (laskulla perushinta + kulutusvaikutusrivi)
pörssi:   (m + W) · K = (m + A + E) · K
ero:      (b + E)·K − (m + A + E)·K = (b − m − A) · K
```

Kaksi seurausta:

1. **Laskulla kulutusvaikutusrivi on `E · K`** – juuri se eurosumma, jonka anturit antavat (`consumption_effect_<jakso>` × `period_kwh`), esim. −0,80 c/kWh × 900 kWh = **−7,20 €**.
2. **Sopimusten välisessä erossa `E` kumoutuu.** Hybridi on pörssisopimusta halvempi täsmälleen silloin, kun `b < m + A`. Oma ajoitus vaikuttaa samalla tavalla kummassakin sopimuksessa, joten ajoituksella tienattu euro on sama kummassa tahansa – kulutusvaikutus kertoo *miten hyvin ajoitit*, ei *kumpi sopimus on halvempi*.

**Esimerkki** (900 kWh): `A = 3,99 c/kWh`, `E = −0,80 c/kWh` → `W = 3,19 c/kWh`; hybridi `b = 4,99 c/kWh` → 4,19 c/kWh; pörssi `m = 0,24 c/kWh` → 3,43 c/kWh; ero 0,76 c/kWh = **6,84 €** hybridin tappioksi, kun taas ajoitus tuotti 7,20 € hyödyn kummassakin sopimuksessa.

```yaml
template:
  - sensor:
      - name: "Kulutusvaikutus euroina (kuukausi)"
        unique_id: kulutusvaikutus_euroina_kk
        unit_of_measurement: "EUR"
        state: >
          {% set e = states('sensor.kulutusvaikutus_consumption_effect_current_month') | float(0) %}
          {% set k = state_attr('sensor.kulutusvaikutus_weighted_average_price_current_month', 'period_kwh') | float(0) %}
          {{ (e * k) | round(2) }}
      - name: "Pörssin keskihinta (kuukausi)"
        unique_id: porssin_keskihinta_kk
        unit_of_measurement: "€/kWh"
        state: >
          {{ (states('sensor.kulutusvaikutus_weighted_average_price_current_month') | float(0)
              - states('sensor.kulutusvaikutus_consumption_effect_current_month') | float(0)) | round(4) }}
      - name: "Ero pörssisähköön (kuukausi)"
        unique_id: ero_porssisahkoon_kk
        unit_of_measurement: "EUR"
        state: >
          {% set b = 0.0499 %}   {# oma perushinta, €/kWh #}
          {% set m = 0.0024 %}   {# pörssisopimuksen marginaali, €/kWh #}
          {% set w = states('sensor.kulutusvaikutus_weighted_average_price_current_month') | float(0) %}
          {% set e = states('sensor.kulutusvaikutus_consumption_effect_current_month') | float(0) %}
          {% set k = state_attr('sensor.kulutusvaikutus_weighted_average_price_current_month', 'period_kwh') | float(0) %}
          {{ ((b - m - (w - e)) * k) | round(2) }}
```

**Mitä vertailu ei mallinna:** siirto, sähkövero, perusmaksut ja muut kiinteät erät ovat molemmilla puolilla samat, joten ne jätetään erotuksesta pois ja lisätään erikseen laskun kokonaissummaa varten. Perushinta `b` ja marginaali `m` ovat sopimuskohtaisia tietoja, eivät integraation asetuksia. Vertailu olettaa saman kulutuksen molemmissa sopimuksissa.

## Vianmääritys

- **Anturin tila on `unknown`:** jaksolle ei ole kertynyt kulutusta, kulutussensorin tila ei ole numeerinen tai pörssihintaa ei ole saatu. Lokiin kirjataan syystä yksi varoitus. Jaksolle, jolla ei ole kulutusta, ei ole kulutuspainotettua keskihintaa.
- **Integraatio odottaa alustusta (*setup retry*):** valittua kulutussensoria ei vielä löydy tai sitä ei tunnisteta energiamittariksi (`kWh`, `Wh`). Home Assistant yrittää alustusta automaattisesti uudelleen, kun sensori tulee käyttöön.
- **Yksikön vaihto katkaisee pitkän aikavälin tilastot:** kun vaihdat hinnan yksikön euroista sentteihin tai takaisin, Home Assistant ei pysty muuntamaan aiempia tilastoja, koska `c/kWh` ei ole sille tuttu yksikkö. Tilastointi jatkuu vasta, kun vanhat tilastot on poistettu: *Asetukset → Kehittäjätyökalut → Tilastot*, hae *kulutusvaikutus* ja poista kunkin hintasensorin tilastot. Samalla poistuvat niiden aiemmat luvut; integraation oma tallennus ja kuluvan kauden laskenta säilyvät ennallaan.
- **Lukemat poikkeavat sähkölaskusta:** tarkista ALV-asetus ja huomioi, että omaa hintasensoria käytettäessä sen arvo luetaan sellaisenaan (`€/kWh`) ilman ALV-muunnosta. Jos integraatio on otettu käyttöön kesken kuukauden, luvut vastaavat sähkölaskua vasta seuraavasta täydestä kalenterikuukaudesta alkaen. Laskun erittely: [Vertailu pörssisähkösopimukseen](#vertailu-pörssisähkösopimukseen).

### Lokitus

Käyttöönotosta kirjataan lokiin yksi `INFO`-rivi (kulutussensori, tunnistettu tyyppi, hintalähde, tarkkuus ja päivityksen liipaisin). Syy siihen, miksi jokin arvo on `unknown` tai jakso ohitetaan, kirjataan kertaalleen `WARNING`-tasona. `DEBUG`-tasolla lokiin tulee lisäksi rivi jokaisesta kyselystä ja jokaisesta päättyneestä jaksosta.

Ota `DEBUG` käyttöön lisäämällä `configuration.yaml`-tiedostoon ja käynnistämällä Home Assistant uudelleen:

```yaml
logger:
  default: warning
  logs:
    custom_components.kulutusvaikutus: debug
```

Loki löytyy kohdasta **Asetukset → Järjestelmä → Lokit** (tai `home-assistant.log`, esim. `ha core logs`). Muista poistaa rivi, kun vianmääritys on tehty.

## Kehitys

Työskentelyohjeet ja komennot löytyvät tiedostosta `AGENTS.md` sekä arkkitehtuuri ja suunnittelupäätökset tiedostosta `ARCHITECTURE.md`.

```bash
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check .
uv run ty check
```

## Versiointi ja julkaisu

1. Päivitä `version`-kenttä tiedostossa `custom_components/kulutusvaikutus/manifest.json` (semver).
2. Yhdistä muutos `main`-haaraan. CI suorittaa yksikkötestit (100 %:n haarakattavuusvaatimus), tietoturva-auditoinnin, linttauksen, tyyppitarkistuksen ja hassfest-validoinnin.
3. Puske versiotagi `v<versio>`: julkaisuputki ajaa tarkistukset uudelleen, paketoi `custom_components/kulutusvaikutus`-hakemiston zip-tiedostoksi ja julkaisee GitHub-releasen, josta Marketplace asentaa integraation. Muutokset tuodaan pull requesteina, joten GitHub kokoaa julkaisun muutoslistan automaattisesti yhdistetyistä pull requesteista.

## Tietolähde ja lisenssi

`sahkotin.fi`-rajapinta on tarkoitettu ei-kaupalliseen käyttöön, ja spot-hintadatan omistaa Nord Pool. Integraatio hakee rajapinnasta vain välimuistista puuttuvat aikavälit.

Julkaistu [MIT-lisenssillä](LICENSE).
