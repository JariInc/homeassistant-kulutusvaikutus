# Plotly-kuvaajat

Kaksi valmista kuvaajaa: reaaliaikainen hintakuvaaja ja kuukauden päivittäiset kustannukset. Molemmat käyttävät [Plotly Graph Card](https://github.com/dbuezas/lovelace-plotly-graph-card) -korttia; asenna se HACSin kautta (haku: *Plotly Graph Card*) tai kortin oman ohjeen mukaan.

## Reaaliaikainen kuvaaja (7 vrk)

Pörssihinta (katkoviiva), kulutuspainotettu keskihinta (viiva) ja kulutusvaikutus (alue). Kaikki kolme ovat yksikössä €/kWh (tai `c/kWh`, jos hinnan yksikkö on vaihdettu asetuksista), joten ne mahtuvat samalle akselille.

```yaml
type: custom:plotly-graph
hours_to_show: 7d
refresh_interval: 30
entities:
  - entity: binary_sensor.kulutusvaikutus_cheap_electricity
    attribute: current_price
    name: Pörssihinta
    unit_of_measurement: "€/kWh"
    line:
      color: "#4c8eda"
      dash: dash
      width: 1.5
  - entity: sensor.kulutusvaikutus_weighted_average_price_current_month
    name: Painotettu keskihinta (kuukausi)
    unit_of_measurement: "€/kWh"
    line:
      color: "#e8a33d"
      width: 2
  - entity: sensor.kulutusvaikutus_consumption_effect_current_month
    name: Kulutusvaikutus (kuukausi)
    unit_of_measurement: "€/kWh"
    fill: tozeroy
    fillcolor: "rgba(46, 160, 67, 0.25)"
    line:
      color: "#2ea043"
      width: 2
layout:
  height: 400
  yaxis:
    title:
      text: €/kWh
    zeroline: true
  legend:
    orientation: h
  hovermode: x unified
config:
  scrollZoom: false
```

### Mistä sarjat tulevat

| Sarja | Lähde | Huom |
|---|---|---|
| Pörssihinta | `binary_sensor.kulutusvaikutus_cheap_electricity` -anturin `current_price`-attribuutti | Sama hinta, jota integraatio käyttää laskennassa, joten se toimii myös `sahkotin.fi`-lähteellä. Jos sinulla on oma pörssihintasensori, korvaa tämä trace sillä: `- entity: sensor.oma_hinta`. |
| Painotettu keskihinta | `sensor.kulutusvaikutus_weighted_average_price_current_month` | Kuukauden kulutuspainotettu keskihinta, joka päivittyy koko ajan. |
| Kulutusvaikutus | `sensor.kulutusvaikutus_consumption_effect_current_month` | `fill: tozeroy` näyttää alijäämän nollaviivan alapuolella (säästö) ja ylijäämän yläpuolella (lisäkulu). |

Kaikki kolme sarjaa ilmoittavat saman `unit_of_measurement`-arvon, jotta kortti piirtää ne samalle akselille. Jos hinnan yksikkö on asetuksissa `c/kWh`, vaihda myös nämä arvot.

## Päivittäiset kustannukset (30 vrk)

Pylväät näyttävät jokaisen vuorokauden kustannukset euroina: mitä kulutus maksoi pörssisähköllä ja mitä se maksoi omalla kulutusvaikutteisella sopimuksella (perushinta + kulutusvaikutus). Kustannus on `päivän kWh × päivän hinta`, joten kuvaaja tarvitsee oman energiamittarin lisäksi integraation päiväanturit.

Korvaa `sensor.oma_energiamittari` omalla mittarillasi ja tarkista anturien nimet omasta Home Assistantista (*Asetukset → Laitteet ja palvelut → Kulutusvaikutus*): suomenkielisessä Home Assistantissa entiteettitunnukset ovat suomeksi, esim. `sensor.kulutusvaikutus_painotettu_keskihinta_kuluva_paiva`. `grid_options` sovittaa kortin koon osiokannassa.

```yaml
type: custom:plotly-graph
grid_options:
  columns: 48
  rows: auto
hours_to_show: 30d
refresh_interval: 300
entities:
  # Apusarja: päivän kulutus energiamittarin kertymästä.
  - entity: sensor.oma_energiamittari
    name: Kulutus
    type: bar
    statistic: sum
    period: day
    unit_of_measurement: "€"
    visible: false
    showlegend: false
    hoverinfo: skip
    filters:
      - delta
      - store_var: kwh
  # Pörssisähkö: päivän ylin painotettu keskihinta (= päivän lopullinen) × päivän kWh.
  - entity: sensor.kulutusvaikutus_weighted_average_price_current_day
    name: Pörssisähkö
    type: bar
    statistic: max
    period: day
    unit_of_measurement: "€"
    marker:
      color: "#4c8eda"
    filters:
      - fn: |
          ({ xs, ys, vars }) => {
            const toEuro = 0.01; // c/kWh -> 0.01, €/kWh -> 1
            const kwh = new Map((vars.kwh?.xs ?? []).map((x, i) => [+x, vars.kwh.ys[i]]));
            return {
              xs,
              ys: ys.map((price, i) => {
                const k = kwh.get(+xs[i]);
                return price == null || k == null ? null : toEuro * price * k;
              }),
            };
          }
  # Apusarja: päivän efektin alin arvo. Negatiivisena päivänä lopullinen arvo on minimi.
  - entity: sensor.kulutusvaikutus_consumption_effect_current_day
    name: Efekti (min)
    type: bar
    statistic: min
    period: day
    unit_of_measurement: "€"
    visible: false
    showlegend: false
    hoverinfo: skip
    filters:
      - store_var: efeff_min
  # Oma sopimus: (perushinta + kulutusvaikutus) × päivän kWh.
  - entity: sensor.kulutusvaikutus_consumption_effect_current_day
    name: Efektiivinen hinta
    type: bar
    statistic: max
    period: day
    unit_of_measurement: "€"
    marker:
      color: "#e8a33d"
    filters:
      - fn: |
          ({ xs, ys, vars }) => {
            // Perushinta samassa yksikössä kuin anturit: c/kWh -> 5.24, €/kWh -> 0.0524.
            const base = 5.24;
            const toEuro = 0.01; // c/kWh -> 0.01, €/kWh -> 1
            const kwh = new Map((vars.kwh?.xs ?? []).map((x, i) => [+x, vars.kwh.ys[i]]));
            const low = new Map((vars.efeff_min?.xs ?? []).map((x, i) => [+x, vars.efeff_min.ys[i]]));
            return {
              xs,
              ys: ys.map((high, i) => {
                const min = low.get(+xs[i]);
                // Päivän efektin lopullinen arvo on se, jonka itseisarvo on suurempi.
                const effect = min == null ? high : high == null ? min : Math.abs(high) >= Math.abs(min) ? high : min;
                const k = kwh.get(+xs[i]);
                return effect == null || k == null ? null : toEuro * k * (base + effect);
              }),
            };
          }
layout:
  height: 400
  barmode: group
  yaxis:
    title:
      text: €
  legend:
    orientation: h
  hovermode: x unified
config:
  scrollZoom: false
```

### Miten kuvaaja laskee

- **Kulutus:** energiamittarin päivittäinen kertymä (`statistic: sum, period: day`) ja `delta`-suodatin antavat päivän kWh:n pitkän aikavälin tilastoista; kortti ei tue `change`-statistiikkaa suoraan.
- **Hinnat:** integraation päiväanturit ovat juoksevia arvoja, jotka nollautuvat keskiyöllä, joten päivän lopullinen luku on sarjan ääriarvo: painotettu keskihinta kasvaa kohden lopullistaan (`statistic: max`) ja kulutusvaikutus liikkuu nollasta joko ylös tai alas (siksi apusarja `statistic: min` ja valinta itseisarvon mukaan). Päiväanturit nollautuvat keskiyöllä, joten jokainen pylväs on itsenäinen eikä kuukauden vaihde näy piikkinä.
- **Akseli:** kaikilla kolmella sarjalla on `unit_of_measurement: "€"`, joten ne osuvat samalle akselille ilman `yaxis`-avainta (kortti jakaa akselit yksikön mukaan). Apusarja on `visible: false`, joten se ei vaikuta akselin skaalaan.
- **Yhdistäminen:** ensimmäinen sarja tallentaa päivän kWh:n `store_var`-suodattimella (`visible: false` piilottaa itse pylvään, mutta suodattimet ajetaan silti). Hintasarjat hakevat `fn`-suodattimessa saman aikaleiman kWh:n `vars.kwh`-sarjasta ja kertovat sillä; jos aikaleima puuttuu, pylväs jää tyhjäksi.

### Jos pylväät eivät näy

1. Avaa selaimen konsoli (**F12**): kortti kertoo siellä suodatinvirheet ja epäonnistuneet tilastohaut.
2. Kokeile ensin pelkkää hintasarjaa ilman `filters`-osaa. Jos pylväät ilmestyvät, vika on `vars.kwh`-sarjassa (energiamittarin `statistic: sum` tai `delta`).
3. Tarkista, että pitkän aikavälin tilastoja on: *Asetukset → Kehittäjätyökalut → Tilastot* → hae *kulutusvaikutus*. Päivätason rivit ilmestyvät vasta, kun integraatio on ollut käynnissä yli tunnin ajan.
4. Lisää `fn`-suodattimen alkuun `console.log(xs.length, ys.slice(0, 3))` nähdäksesi, tuleeko sarjaan yhtään arvoa – `null` tarkoittaa, ettei kyseiselle päivälle löytynyt arvoa.
5. `statistic: state` palautti tyhjän sarjan näille antureille – käytä `max`/`min`-ääriarvoja kuten esimerkissä. Jos arvot ovat silti tyhjiä, jätä `statistic` pois ja käytä tilahistoriaa lyhyemmällä `hours_to_show`-arvolla.

### Huomiot

- Korvaa `sensor.oma_energiamittari` integraatiolle annetulla kulutussensorilla ja `0.0799` sopimuksesi perushinnalla (€/kWh).
- **Yksiköt ovat pakollinen tarkistus.** Integraation anturit näyttävät saman yksikön kuin asetusten *Hinnan yksikkö*: `€/kWh` tai `c/kWh`. Jos anturin tila on esim. `4,21` eikä `0,0421`, yksikkö on sentti – aseta silloin `base = 7.99` ja `toEuro = 0.01` molempiin `fn`-suodattimiin. Väärä yksikkö näkyy juuri negatiivisina tai satakertaisina kustannuksina, koska perushinta ja efektin arvo ovat tällöin eri yksiköissä.
- Pitkän aikavälin tilastot säilyvät vuosia, joten 30 päivää riittää hyvin, vaikka `recorder` tyhjentäisi tilahistorian 10 päivän jälkeen. Integraation päiväantureiden tilastot alkavat käyttöönotosta.
- Jos haluat mieluummin hintakäyrät kuin eurosummat, poista apusarja ja kertolasku – jäljelle jää kaksi ääriarvopylvässarjaa anturin omassa yksikössä.
- Jos efektiivinen hinta on aidosti negatiivinen, kulutusvaikutus on suurempi kuin perushinta. Tarkista ensin yksiköt; jos ne ovat oikein, päivä oli niin halpa, että sopimuksen hinta painui nollan alle.

## Yleiset huomiot

- Kuukausianturit ovat juoksevia arvoja ja nollautuvat kuun 1. päivänä, joten kuukauden rajan yli ulottuva kuvaaja näyttää hypyn. Lyhyempi `hours_to_show` (esim. `48h`) tekee muutoksista luettavampia.
- Attribuutin historia tulee Home Assistantin `recorder`-tietokannasta, jonka oletusarvoinen säilytysaika on 10 päivää – `hours_to_show: 7d` mahtuu siihen. Jos anturi on rajattu tallennuksen ulkopuolelle, katkoviiva jää tyhjäksi – käytä silloin omaa hintasensoria.
- Hinnan yksikön vaihto (`€/kWh` ↔ `c/kWh`) kertoo kaikki kolme sarjaa sadalla; päivitä myös akselin otsikko.
- `refresh_interval` on sekunteina. Integraatio päivittää anturit valitun päivityksen liipaisimen mukaan, joten kovin tiheä päivitys ei tuo uutta tietoa.
- Älä kirjoita sarjan `yaxis`-arvoksi paljasta `y`-kirjainta: YAML voi tulkita sen booleaniksi ja kortti kaatuu virheeseen `yaxis.slice is not a function`. Käytä tarvittaessa lainausmerkkejä (`yaxis: "y"`); näissä esimerkeissä akselit muodostuvat yksiköistä, joten avainta ei tarvita.
