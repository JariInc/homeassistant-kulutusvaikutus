# Kulutusvaikutus – Home Assistant -integraatio

**English summary.** This custom integration for Home Assistant computes the Finnish electricity-contract *kulutusvaikutus* in real time: the billing month's average spot price minus your consumption-weighted average spot price, in €/kWh. It reads spot prices from sahkotin.fi (or your own price sensor) and consumption from an energy or power sensor, exposes the figures per billing month and for day-aligned rolling windows (7/14/30/60 days) as sensors, and adds a "cheap electricity now" indicator. Install it through HACS (add this repository as a custom repository, category *Integration*), configure the price source and the consumption sensor, and compare the sensors with your bill. Requires Home Assistant 2026.12 or later. The rest of this README is in Finnish.

## Mikä tämä on

Kulutusvaikutus-sähkösopimuksessa hinnaksi muodostuu kullekin laskutuskuukaudelle sähkön keskimääräinen markkinahinta vähennettynä kulutuksella painotetulla keskihinnalla. Tämä integraatio laskee sen reaaliajassa:

- **kulutusvaikutus** = pörssihintojen keskiarvo − kulutuspainotteinen keskihinta (€/kWh), laskutuskuukausittain (Helsingin aikaa; alkaa alusta joka kuukauden ensimmäinen päivä);
- lisäksi valittavissa olevat jaksot: viimeiset 7 / 14 / 30 / 60 päivää (päivätasoisesti: tänään sekä N−1 edellistä päivää);
- **halpa sähkö nyt**: on, kun nykyinen pörssihinta on alle vertailujakson painotetun keskihinnan – silloin kuluttaminen alentaa omaa keskihintaasi.

## Asennus

1. Asenna [HACS](https://hacs.xyz), jos sitä ei vielä ole.
2. HACS → kolme pistettä → *Custom repositories* → lisää `https://github.com/JariInc/homeassistant-kulutusvaikutus`, kategoria *Integration*.
3. HACS → hae *Kulutusvaikutus* → *Lataa*.
4. Käynnistä Home Assistant uudelleen.

Vaatimukset: Home Assistant 2026.12 tai uudempi (Python 3.14.2). Integraatio ei tuo mukanaan ylimääräisiä riippuvuuksia.

## Käyttöönotto

*Asetukset → Laitteet ja palvelut → Lisää integraatio* → hae *Kulutusvaikutus*.

| Asetus | Merkitys | Oletus |
|---|---|---|
| Pörssihinnan lähde | `sahkotin.fi` (ilmainen, ei-kaupallinen rajapinta, Nord Poolin hinnat) tai oma sensori, jonka tila on €/kWh | sahkotin.fi |
| Pörssihintasensori | vain, kun lähde on sensori | – |
| Kulutussensori | energiamittari (kWh, `device_class: energy`) tai tehosensori (W tai kW) | – |
| Hinnan tarkkuus | tunnit tai 15 minuuttia | tunnit |
| Hinnat sisältävät ALV:n | 25,5 %; vastaa sähkölaskun lukuja | kyllä |
| Lisäjaksot | 7 / 14 / 30 / 60 päivää | 30 päivää |
| Halpan sähkön vertailujakso | kulukausi tai jokin valituista lisäjaksota | kulukausi |
| Päivitysväli | 1 / 5 / 15 / 30 / 60 minuuttia; enintään yhtä pitkä kuin hintaväli (15 minuutin hinnoille enintään 15 min) | 15 min |

Tarkkuutta, ALV-kantaa, jaksoja, vertailujaksoa ja päivitysväliä voi muuttaa integraation asetuksista. Lähteen ja sensorien muuttaminen vaatii integraation poistamisen ja lisäämisen uudelleen. Integraatio odottaa asennusta (*setup retry*), kunnes kulutussensori on energiamittari tai tehosensori.

## Anturit

Entiteettien tunnukset ovat englanniksi, nimet suomeksi (Home Assistantin kielestä riippuen).

| Entiteetti | Nimi | Merkitys |
|---|---|---|
| `sensor.…_consumption_effect_<jakso>` | Kulutusvaikutus (kulukausi / viimeiset N päivää) | €/kWh; `unknown`, kun jaksossa ei ole vielä kulutusta |
| `sensor.…_weighted_average_price_<jakso>` | Painotettu keskihinta (jakso) | €/kWh |
| `sensor.…_cheap_electricity_ratio` | Sähkön halpuus (0–1) | 0 = hinta ei ole alle vertailujakson keskihinnan, 1 = selvästi alle |
| `binary_sensor.…_cheap_electricity` | Halpa sähkö | päällä, kun nykyhinta on alle vertailujakson painotetun keskihinnan |

Attribuutit: `period_start`, `period_end`, `period_kwh`, `intervals`, `resolution`, `vat_included`, `price_source`, `last_update`. Kulukausiantureilla lisäksi edellisen, päättyneen kuukauden luvut laskun tarkistamiseen: `previous_month`, `previous_month_effect`, `previous_month_weighted_average_price`, `previous_month_kwh`.

## Miten lasketaan

- Kun hintaväli päättyy, siitä muodostuu yksi rivi: hinta (sahkotin.fi:n välimuistista tai omasta sensorista) ja kulutus (energiamittarin lukemien erotus välin alussa ja lopussa; tehosensorilla teho × aika).
- Kuukauden ja jaksot lasketaan päivittäisistä sumeista (Helsingin päivätä kohti), jotka tallennetaan Home Assistantin tallennustilaan: uudelleenkäynnistyksen jälkeen laskenta jatkuu siitä, mihin se jäi.
- Kulukausi alkaa siitä hetkestä, jolloin integraatio otettiin käyttöön. Erillistä täydennystä aiemmista päivistä (recorder tai tilastot) ei tehdä.
- Suomen kesäaika huomioidaan: hintavälit ja kuukauden vaihtumiset ovat Helsingin aikaa. Päivä, jolloin kelloja siirretään, saa 23 tai 25 tunnin verran rivejä.
- Ilman kulutusta olevat välit kuuluvat keskimääräiseen hintaan mutta eivät painotettuun. Puuttuva mittarin lukema tai hinta ohitetaan varoituksella, ei kaatumalla.
- sahkotin.fi:n hinnat haetaan viimeistään kello 15 (Helsinki) seuraavaa päivää varten. Jos haku epäonnistuu, käytetään välimuistissa olevia hintoja ja yritetään uudelleen 30 sekunnin päästä, enintään 15 minuutin välein.

## Vianetsinty

- Anturit näyttävät `unknown`: yhtään hintaväliä ei ole vielä päättynyt, kulutussensorin tila ei ole numeerinen, tai hintaa ei saatu. Loki kertoo syyn kerran.
- Integraatio on *setup retry* -tilassa: kulutussensori puuttuu tai se ei ole energiamittari (kWh) tai tehosensori (W, kW).
- Hintalähde: jos käytät omaa sensoria, sen arvo käytetään sellaisenaan (€/kWh); ALV-asetus koskee vain sahkotin.fi:tä.

## Kehittäminen

Työskentelysäännöt ja komennot: `AGENTS.md`. Suunnittelu, rajapinnat ja tehdyt päätökset: `ARCHITECTURE.md`. Vaiheistettu toteutussuunnitelma: `IMPLEMENTATION.md`. Komennot: `uv sync`, `uv run pytest`, `uv run ruff check .`, `uv run ty check`.

## Versiointi ja julkaisu

1. Päivitä `version` tiedostossa `custom_components/kulutusvaikutus/manifest.json` (semver).
2. Yhdistä muutos `main`-haaraan. CI ajaa testit (kattavuus 100 %), riippuvuuksien auditoinnin, lintin, tyyppitarkistuksen ja hassfestin.
3. Lisää tagi `v<versio>`: julkaisutyönkulku pakettoi `custom_components/kulutusvaikutus` zip-tiedostoksi, jonka HACS asentaa.

sahkotin.fi:n rajapinta on ilmaisena käytettävissä ei-kaupalliseen käyttöön; pörssihintojen omistaa Nord Pool. Integraatio kuormittaa rajapintaa vain hakiessaan puuttuvia ajanjaksoja.
