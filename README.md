# Kulutusvaikutus – Home Assistant -integraatio

![Coverage](https://codecov.io/gh/JariInc/homeassistant-kulutusvaikutus/branch/main/graph/badge.svg)
![Python 3.14+](https://img.shields.io/badge/python-3.14%2B-blue)
![Home Assistant 2026.12+](https://img.shields.io/badge/Home%20Assistant-2026.12%2B-blue)
![Dependencies](https://img.shields.io/badge/dynamic/toml?url=https%3A%2F%2Fraw.githubusercontent.com%2FJariInc%2Fhomeassistant-kulutusvaikutus%2Fmain%2Fpyproject.toml&query=%24.project.dependencies.length&label=dependencies&color=blue)
![License: MIT](https://img.shields.io/github/license/JariInc/homeassistant-kulutusvaikutus)
![Downloads](https://img.shields.io/github/downloads/JariInc/homeassistant-kulutusvaikutus/total)

**English summary.** Home Assistant custom integration that calculates the Finnish electricity-contract *kulutusvaikutus* in real time and exposes it as sensors. The rest of this document is in Finnish.

## Mikä tämä on

Kulutusvaikutteisessa sähkösopimuksessa (ns. hybridisopimus) kiinteään perushintaan lisätään tai siitä vähennetään kuukausittainen *kulutusvaikutus*, joka määräytyy kulutuksen ajoituksen perusteella. Tämä integraatio laskee kulutusvaikutuksen reaaliajassa ja tarjoaa apusensoreita kulutuksen optimointiin:

- **Kulutusvaikutus** = `oma kulutuspainotettu keskihinta − pörssisähkön keskihinta` (`€/kWh`). Laskutuskausi on aina täysi kalenterikuukausi Suomen aikaa ja nollautuu kuun 1. päivänä.
- **Kuluva päivä ja kuukausi:** kulutusvaikutus ja painotettu keskihinta lasketaan aina sekä kuluvalle päivälle että kuluvalle kalenterikuukaudelle.
- **Liukuvat tarkastelujaksot:** näiden rinnalle voi valita viimeiset 7, 14, 30 ja 60 vuorokautta.
- **Halvan sähkön ilmaisin:** kertoo reaaliajassa, alittaako nykyinen pörssihinta valitun vertailujakson painotetun keskihinnan – toisin sanoen, laskeeko sähkön käyttö juuri nyt omaa keskihintaasi.

### Kulutusvaikutteisia sähkösopimuksia

Kulutusvaikutteisia sähkösopimuksia ovat esim.:

- Fortum Duo
- Helen Välkkysähkö
- Oomi Jousto

Tarkempi hintavertailu ja lisää vaihtoehtoja löytyvät sivulta [sahko.oik.ee](https://sahko.oik.ee/fi).

<!-- ha-marketplace:exclude-start -->
## Asennus

Integraatio asennetaan [Home Assistant Marketplacesta](https://www.home-assistant.io/integrations/marketplace/) omana repositoriona (*custom repository*), koska se ei ole Marketplacen oletusluettelossa.

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=JariInc&repository=homeassistant-kulutusvaikutus&category=integration)

Tai käsin:

1. Avaa **Asetukset → Marketplace**.
2. Valitse **Lisää linkistä** (*Add from link*) ja liitä osoitteeksi `https://github.com/JariInc/homeassistant-kulutusvaikutus`. Oman repositorion lisääminen pyytää ensin yhdistämään GitHub-tilin.
3. Asenna *Kulutusvaikutus* listauksesta (*Install*). Marketplace asentaa uusimman julkaistun version.
4. Käynnistä Home Assistant uudelleen, jos Home Assistant pyytää sitä.
5. Ota integraatio käyttöön: **Asetukset → Laitteet ja palvelut → Lisää integraatio → Kulutusvaikutus**, ja valitse pörssihinnan lähde, kulutussensori sekä jaksot.

Vaatimukset: Home Assistant 2026.12 tai uudempi (`hacs.json` asettaa saman vähimmäisversion, joten Marketplace ei tarjoa asennusta vanhemmalle HA:lle).
<!-- ha-marketplace:exclude-end -->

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
| Efektiivinen hinta | Luo kuluvalle kuukaudelle efektiivisen hinnan anturin: sopimuksen perushinta + kulutusvaikutus | Ei käytössä |
| Sopimuksen perushinta | Sopimuksen perushinta (*perushinta*) sentteinä kilowattitunnilta, esim. `7,99`; pakollinen, kun efektiivinen hinta on käytössä | – |

Hinnan tarkkuutta, ALV-valintaa, lisäjaksoja, vertailujaksoa, päivityksen liipaisinta, efektiivisen hinnan asetusta ja perushintaa voi muuttaa jälkikäteen integraation asetuksista (*Määritä*). Hintalähteen tai kulutussensorin vaihtaminen edellyttää integraation poistamista ja lisäämistä uudelleen.

## Anturit

Entiteettitunnukset (`entity_id`) muodostetaan englanniksi, ja näyttönimet määräytyvät Home Assistantin kieliasetuksen mukaan.

| Entiteetti | Kuvaus |
|---|---|
| `sensor.kulutusvaikutus_consumption_effect_<jakso>` | Jakson kulutusvaikutus (`€/kWh` tai `c/kWh`); tila on `unknown`, kunnes jaksolla on kulutusta |
| `sensor.kulutusvaikutus_weighted_average_price_<jakso>` | Jakson kulutuspainotettu keskihinta (`€/kWh` tai `c/kWh`) |
| `sensor.kulutusvaikutus_effective_price_current_month` | Efektiivinen hinta (`€/kWh` tai `c/kWh`): sopimuksen perushinta + kuluvan kuukauden kulutusvaikutus. Vain kun *Efektiivinen hinta* on valittu asetuksista |
| `binary_sensor.kulutusvaikutus_cheap_electricity` | Halpa sähkö: päällä (`on`), kun nykyhinta alittaa vertailujakson painotetun keskihinnan |

`<jakso>` on `current_day` (kuluva päivä), `current_month` (kuluva kuukausi), `last_7_days`, `last_14_days`, `last_30_days` tai `last_60_days`. Kuluva päivä ja kuluva kuukausi ovat aina mukana; 7/14/30/60 päivän jaksot valitaan asetuksista. Kun jakson valinnan poistaa, sen anturit poistetaan käytöstä (integraation poistamana), ja valinta palauttaa samat anturit entiselleen. Itse poistettu anturi pysyy poissa käytöstä.

Lisäattribuutit:
- **Jaksoanturit:** `period_start`, `period_end`, `period_kwh`, `intervals`, `resolution`, `vat_included`, `price_source`, `last_update`.
- **Kulutusvaikutuksen ja keskihinnan kuukausianturit** (`consumption_effect_current_month`, `weighted_average_price_current_month`): yllä mainittujen lisäksi edellisen päättyneen kuukauden luvut sähkölaskun tarkistamista varten: `previous_month`, `previous_month_effect`, `previous_month_weighted_average_price`, `previous_month_kwh`, sekä `monthly`: kuluneet kuukaudet (enintään 12) riveinä `{month, kwh, effect, weighted_average, simple_average}` kuvaajia varten.
- **Efektiivisen hinnan anturi:** `base_price` (sopimuksen perushinta näyttöyksikössä) sekä jaksoanturin tiedot (`period_*` ja yhteiset metatiedot) – ei kuukausiarkistoja, jotka ovat vain kahdella varsinaisella kuukausianturilla.
- **Halvan sähkön binäärianturi:** `current_price`, `weighted_average`, `tracking_period` ja yhteiset metatiedot, joihin kuuluu `price_unit`.

Laskuesimerkit: [Käyttötapaukset](docs/kayttotapaukset.md) – laitekohtainen osuus ja vertailu pörssisähkösopimukseen.

Valmiit kuvaajat: [Plotly-kuvaajat](docs/plotly-kuvaajat.md) – reaaliaikainen hintakuvaaja ja kuukausikustannukset pylväinä.

## Laskentaperiaatteet

- **Jaksotus:** kun tunti- tai varttijakso päättyy, sen hinta ja kulutus summataan kyseisen vuorokauden lukuihin. Kulutus saadaan energiamittarin jakson loppu- ja alkulukeman erotuksesta. Kuluva jakso näkyy luvuissa alustavana koko ajan: arvot päivittyvät valitun liipaisimen mukaan ja hintajakson vaihtuessa aina, ja jakson päättyessä alustava rivi korvautuu lopullisella. Yksinkertaisessa keskihinnassa kuluvan jakson hinta painotetaan kuluneella osuudella jaksosta, joten arvo ei hyppää hintajakson vaihtuessa.
- **Tallennus ja uudelleenkäynnistys:** päiväkohtaiset summat tallennetaan Home Assistantin omaan tallennustilaan (`.storage`), joten laskenta jatkuu uudelleenkäynnistyksen jälkeen siitä, mihin se jäi. Hinnan tarkkuuden vaihtaminen nollaa kaikki tallennetut päiväsummat – myös edellisen kuukauden ja kuukausihistorian – ja lokiin kirjataan siitä yksi varoitus. ALV-perusteen vaihtaminen sen sijaan skaalaa tallennetut summat uudelleen (sahkotin.fi-hinnoissa ALV on 25,5 %), joten historia säilyy.
- **Ei takautuvaa täydennystä:** uudessa asennuksessa laskenta alkaa käyttöönottohetkestä – kuluvan kuukauden aiempia päiviä ei haeta takautuvasti Home Assistantin historiasta (`recorder`) tai tilastoista.
- **Aikavyöhyke ja kesäaika:** kuukausirajat ja hintajaksot määräytyvät Suomen ajan (`Europe/Helsinki`) mukaan. Kellonsiirtopäivinä vuorokaudessa on 23 tai 25 tuntia.
- **Nollakulutus ja puuttuvat tiedot:** jaksot, joissa kulutus on nolla, lasketaan mukaan pörssisähkön keskihintaan, mutta ne eivät vaikuta kulutuspainotettuun keskihintaan. Jos hintatieto puuttuu, jakso ohitetaan. Jos mittarilukema puuttuu, jakson hinta lasketaan edelleen mukaan keskihintaan mutta sen kulutus jää laskuista pois; mittari, joka palaa jakson aikana, lasketaan lukeman paluusta lähtien. Lokiin kirjataan kustakin puutteesta kertaalleen varoitus.
- **Efektiivinen hinta:** valinnainen anturi, joka lisää sopimuksen perushinnan (*perushinta*) kulutusvaikutukseen: `efektiivinen hinta = perushinta + kulutusvaikutus`. Perushinta syötetään sentteinä kilowattitunnilta sellaisenaan kuin sopimuksessa lukee, eikä siihen lisätä ALV:ta eikä siihen sovelleta hintalähdettä. Anturi luodaan vain kuluvalle kuukaudelle eli laskutusjaksolle.
- **Hintojen haku ja vikasietoisuus:** seuraavan vuorokauden hinnat haetaan `sahkotin.fi`-palvelusta päivittäin klo 15 Suomen aikaa (satunnaisesti enintään 10 min myöhemmin, jotta eri asennukset eivät hae samalla hetkellä) sekä tarvittaessa puuttuvilta jaksoilta. Jos haku epäonnistuu, käytetään välimuistissa olevia hintoja ja hakua yritetään uudelleen kasvavin, satunnaistetuin välein (30 s → enintään 15 min). Samalla hinnan tarkkuudella ja ALV-asetuksella toimivat integraatiot käyttävät yhteistä hintavälimuistia ja tekevät korkeintaan yhden haun kerrallaan, joten useampi asennus ei hae samoja hintoja moneen kertaan.

## Vianmääritys

- **Anturin tila on `unknown`:** jaksolle ei ole kertynyt kulutusta, kulutussensorin tila ei ole numeerinen tai pörssihintaa ei ole saatu. Lokiin kirjataan syystä yksi varoitus. Jaksolle, jolla ei ole kulutusta, ei ole kulutuspainotettua keskihintaa.
- **Integraatio odottaa alustusta (*setup retry*):** valittua kulutussensoria ei vielä löydy tai sitä ei tunnisteta energiamittariksi (`kWh`, `Wh`). Home Assistant yrittää alustusta automaattisesti uudelleen, kun sensori tulee käyttöön.
- **Yksikön vaihto katkaisee pitkän aikavälin tilastot:** kun vaihdat hinnan yksikön euroista sentteihin tai takaisin, Home Assistant ei pysty muuntamaan aiempia tilastoja, koska `c/kWh` ei ole sille tuttu yksikkö. Tilastointi jatkuu vasta, kun vanhat tilastot on poistettu: *Asetukset → Kehittäjätyökalut → Tilastot*, hae *kulutusvaikutus* ja poista kunkin hintasensorin tilastot. Samalla poistuvat niiden aiemmat luvut; integraation oma tallennus ja kuluvan kauden laskenta säilyvät ennallaan.
- **Lukemat poikkeavat sähkölaskusta:** tarkista ALV-asetus ja huomioi, että omaa hintasensoria käytettäessä sen arvo luetaan sellaisenaan (`€/kWh`) ilman ALV-muunnosta. Jos integraatio on otettu käyttöön kesken kuukauden, luvut vastaavat sähkölaskua vasta seuraavasta täydestä kalenterikuukaudesta alkaen. Laskun erittely: [Vertailu pörssisähkösopimukseen](docs/kayttotapaukset.md#vertailu-pörssisähkösopimukseen).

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

1. Päivitä `version`-kenttä tiedostossa `custom_components/kulutusvaikutus/manifest.json` (semver) ja sama versio tiedostoon `pyproject.toml`, jotta versiot pysyvät samoina.
2. Yhdistä muutos `main`-haaraan. CI suorittaa yksikkötestit (100 %:n haarakattavuusvaatimus), tietoturva-auditoinnin, linttauksen, tyyppitarkistuksen ja hassfest-validoinnin.
3. Puske versiotagi `v<versio>`: julkaisuputki ajaa tarkistukset uudelleen, paketoi `custom_components/kulutusvaikutus`-hakemiston zip-tiedostoksi ja julkaisee GitHub-releasen, josta Marketplace asentaa integraation. Muutokset tuodaan pull requesteina, joten GitHub kokoaa julkaisun muutoslistan automaattisesti yhdistetyistä pull requesteista.

## Tietolähde ja lisenssi

`sahkotin.fi`-rajapinta on tarkoitettu ei-kaupalliseen käyttöön, ja spot-hintadatan omistaa Nord Pool. Integraatio hakee rajapinnasta vain välimuistista puuttuvat aikavälit.

Julkaistu [MIT-lisenssillä](LICENSE).
