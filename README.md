# Kulutusvaikutus – Home Assistant -integraatio

**English summary.** This custom integration for Home Assistant calculates the Finnish electricity-contract *kulutusvaikutus* in real time: the billing month's consumption-weighted average spot price minus the simple average spot price, in €/kWh, signed as on the bill (negative = credit). It reads spot prices from sahkotin.fi (or your own price sensor) and consumption from an energy sensor, exposes the figures per billing month and for day-aligned windows (7/14/30/60 days) as sensors, and provides a "cheap electricity now" indicator. Install it from the Marketplace built into Home Assistant (*Settings → Marketplace → Add from a GitHub link*), select your price source and consumption sensor, and compare the values with your electricity bill. Requires Home Assistant 2026.12 or newer. The rest of this document is in Finnish.

## Mikä tämä on

Kulutusvaikutteisessa sähkösopimuksessa (ns. hybridisopimus) kiinteään perushintaan lisätään tai siitä vähennetään kuukausittainen *kulutusvaikutus*, joka määräytyy kulutuksen ajoituksen perusteella. Tämä integraatio laskee kulutusvaikutuksen reaaliajassa:

- **Kulutusvaikutus** = `oma kulutuspainotettu keskihinta − pörssisähkön keskihinta` (`€/kWh`). Laskutuskausi on aina täysi kalenterikuukausi Suomen aikaa ja nollautuu kuun 1. päivänä.
- **Kuluva päivä ja kuukausi:** kulutusvaikutus ja painotettu keskihinta lasketaan aina sekä kuluvalle päivälle (nollautuu keskiyöllä Suomen aikaa) että kuluvalle kalenterikuukaudelle.
- **Liukuvat tarkastelujaksot:** näiden rinnalle voi valita viimeiset 7, 14, 30 ja 60 vuorokautta (päivätasoisesti: kuluva päivä ja N−1 edellistä päivää).
- **Halvan sähkön ilmaisin:** kertoo reaaliajassa, alittaako nykyinen pörssihinta valitun vertailujakson painotetun keskihinnan – toisin sanoen, laskeeko sähkön käyttö juuri nyt omaa keskihintaasi.

## Asennus

[Marketplace](https://www.home-assistant.io/integrations/marketplace/) on osa Home Assistantia 2026.11 alkaen, joten erillistä asennusta ei tarvita:

1. Avaa **Asetukset → Marketplace**.
2. Valitse **Add from a GitHub link** (*Add from link*) ja liitä osoitteeksi `https://github.com/JariInc/homeassistant-kulutusvaikutus`. Valitse tyypiksi *Integration*, jos Marketplace kysyy sitä. Oman repositorion lisääminen pyytää ensin yhdistämään GitHub-tilin.
3. Asenna *Kulutusvaikutus* listauksesta (*Install*).
4. Käynnistä Home Assistant uudelleen, jos Home Assistant pyytää sitä.

Vaatimukset: Home Assistant 2026.12 tai uudempi (Python ≥ 3.14.2). Integraatio ei asenna ulkoisia lisäkirjastoja.

## Käyttöönotto

Avaa *Asetukset → Laitteet ja palvelut → Lisää integraatio* ja hae *Kulutusvaikutus*.

| Asetus | Kuvaus | Oletus |
|---|---|---|
| Pörssihinnan lähde | `sahkotin.fi` (maksuton rajapinta ei-kaupalliseen käyttöön, Nord Pool -hinnat) tai oma Home Assistant -sensori (`€/kWh`) | `sahkotin.fi` |
| Pörssihintasensori | Oma hintasensori (`€/kWh`); pakollinen, kun lähteeksi on valittu sensori | – |
| Kulutussensori | Kumulatiivinen energiamittari (`kWh` / `Wh`, `device_class: energy`); muu sensori hylätään jo asennuslomakkeella | – |
| Hinnan tarkkuus | Tuntihinta tai varttihinta (15 min) | Tuntihinta |
| Hinnat sisältävät ALV:n | Lisää `sahkotin.fi`-hintoihin 25,5 %:n arvonlisäveron, jolloin luvut vastaavat kuluttajan sähkölaskua | Kyllä |
| Lisäjaksot | Kuluvan kuukauden lisäksi luotavat tarkastelujaksot (7 / 14 / 30 / 60 päivää) | 30 päivää |
| Halvan sähkön vertailujakso | Kuluva kuukausi tai jokin valituista lisäjaksoista | Kuluva kuukausi |
| Päivityksen liipaisin | Milloin arvot lasketaan uudelleen: `realtime` (jokaisella mittarin päivityksellä, enintään kerran sekunnissa), `1wh`, `10wh`, `100wh`, `1kwh` (kun mittarilukema on muuttunut vähintään sen verran) tai `price_period` (vain hintajakson vaihtuessa). Hintajakson vaihtuessa arvot päivittyvät aina | `10wh` |

Hinnan tarkkuutta, ALV-valintaa, lisäjaksoja, vertailujaksoa ja päivityksen liipaisinta voi muuttaa jälkikäteen integraation asetuksista (*Määritä*). Hintalähteen tai kulutussensorin vaihtaminen edellyttää integraation poistamista ja lisäämistä uudelleen.

## Anturit

Entiteettitunnukset (`entity_id`) muodostetaan englanniksi, ja näyttönimet määräytyvät Home Assistantin kieliasetuksen mukaan.

| Entiteetti | Kuvaus |
|---|---|
| `sensor.kulutusvaikutus_consumption_effect_<jakso>` | Jakson kulutusvaikutus (`€/kWh`); tila on `unknown`, kunnes jaksolla on kulutusta |
| `sensor.kulutusvaikutus_weighted_average_price_<jakso>` | Jakson kulutuspainotettu keskihinta (`€/kWh`) |
| `sensor.kulutusvaikutus_cheap_electricity_ratio` | Sähkön edullisuussuhde `0–1`: `0`, kun nykyhinta on vähintään vertailujakson keskihinnan verran, ja `1`, kun hinta alittaa keskihinnan vähintään sen itseisarvon verran (positiivisella keskihinnalla `≤ 0 €/kWh`) |
| `binary_sensor.kulutusvaikutus_cheap_electricity` | Halpa sähkö: päällä (`on`), kun nykyhinta alittaa vertailujakson painotetun keskihinnan |

`<jakso>` on `current_day` (kuluva päivä), `current_month` (kuluva kuukausi), `last_7_days`, `last_14_days`, `last_30_days` tai `last_60_days`. Kuluva päivä ja kuluva kuukausi ovat aina mukana; 7/14/30/60 päivän jaksot valitaan asetuksista.

Lisäattribuutit:
- **Jaksoanturit:** `period_start`, `period_end`, `period_kwh`, `intervals`, `resolution`, `vat_included`, `price_source`, `last_update`.
- **Kuluvan kuukauden anturit:** yllä mainittujen lisäksi edellisen päättyneen kuukauden luvut sähkölaskun tarkistamista varten: `previous_month`, `previous_month_effect`, `previous_month_weighted_average_price`, `previous_month_kwh`.
- **Halvan sähkön anturit:** `current_price`, `weighted_average` (sekä binäärianturilla `tracking_period`) ja yhteiset metatiedot.

## Laskentaperiaatteet

- **Jaksotus:** kun tunti- tai varttijakso päättyy, sen hinta ja kulutus summataan kyseisen vuorokauden lukuihin. Kulutus saadaan energiamittarin jakson loppu- ja alkulukeman erotuksesta. Kuluva jakso näkyy luvuissa alustavana koko ajan: arvot päivittyvät valitun liipaisimen mukaan ja hintajakson vaihtuessa aina, ja jakson päättyessä alustava rivi korvautuu lopullisella.
- **Tallennus ja uudelleenkäynnistys:** päiväkohtaiset summat tallennetaan Home Assistantin omaan tallennustilaan (`.storage`), joten laskenta jatkuu uudelleenkäynnistyksen jälkeen siitä, mihin se jäi.
- **Ei takautuvaa täydennystä:** uudessa asennuksessa laskenta alkaa käyttöönottohetkestä – kuluvan kuukauden aiempia päiviä ei haeta takautuvasti Home Assistantin historiasta (`recorder`) tai tilastoista.
- **Aikavyöhyke ja kesäaika:** kuukausirajat ja hintajaksot määräytyvät Suomen ajan (`Europe/Helsinki`) mukaan. Kellonsiirtopäivinä vuorokaudessa on 23 tai 25 tuntia.
- **Nollakulutus ja puuttuvat tiedot:** jaksot, joissa kulutus on nolla, lasketaan mukaan pörssisähkön keskihintaan, mutta ne eivät vaikuta kulutuspainotettuun keskihintaan. Jos mittarilukema tai hintatieto puuttuu, jakso ohitetaan ja lokiin kirjataan kertaalleen varoitus.
- **Hintojen haku ja vikasietoisuus:** seuraavan vuorokauden hinnat haetaan `sahkotin.fi`-palvelusta päivittäin klo 15 Suomen aikaa sekä tarvittaessa puuttuvilta jaksoilta. Jos haku epäonnistuu, käytetään välimuistissa olevia hintoja ja hakua yritetään uudelleen kasvavin välein (30 s → enintään 15 min).

## Vianmääritys

- **Anturin tila on `unknown`:** jaksolle ei ole kertynyt kulutusta, kulutussensorin tila ei ole numeerinen tai pörssihintaa ei ole saatu. Lokiin kirjataan syystä yksi varoitus. Jaksolle, jolla ei ole kulutusta, ei ole kulutuspainotettua keskihintaa.
- **Integraatio odottaa alustusta (*setup retry*):** valittua kulutussensoria ei vielä löydy tai sitä ei tunnisteta energiamittariksi (`kWh`, `Wh`). Home Assistant yrittää alustusta automaattisesti uudelleen, kun sensori tulee käyttöön.
- **Lukemat poikkeavat sähkölaskusta:** tarkista ALV-asetus ja huomioi, että omaa hintasensoria käytettäessä sen arvo luetaan sellaisenaan (`€/kWh`) ilman ALV-muunnosta. Jos integraatio on otettu käyttöön kesken kuukauden, luvut vastaavat sähkölaskua vasta seuraavasta täydestä kalenterikuukaudesta alkaen.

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

Työskentelyohjeet ja komennot löytyvät tiedostosta `AGENTS.md`, arkkitehtuuri ja suunnittelupäätökset tiedostosta `ARCHITECTURE.md` sekä vaiheistus tiedostosta `IMPLEMENTATION.md`.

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
