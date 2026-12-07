# Käyttötapaukset

Kaksi laskuesimerkkiä: yksittäisen laitteen osuus kulutusvaikutuksesta ja kulutusvaikutteisen sopimuksen vertailu pörssisähkösopimukseen.

Merkinnät: $K$ = jakson kulutus (kWh), $W$ = kulutuspainotettu keskihinta, $A$ = pörssisähkön yksinkertainen keskihinta ja $E = W - A$ = kulutusvaikutus. Integraatio ei julkaise $A$:ta omana anturina, mutta $A = W - E$ (molemmat samasta jaksosta ja samassa yksikössä).

## Yksittäisen laitteen osuus kulutusvaikutuksesta

Jakson kulutusvaikutus jakautuu laitteiden kesken täsmälleen niiden kWh-osuuksien suhteessa. Jaetaan kulutus laitteeseen ($K_d$) ja muuhun kulutukseen ($K_o$, $K = K_d + K_o$):

$$
\begin{aligned}
E &= \frac{\sum p_i k_i}{K} - A
   = \frac{\sum p_i k_{d,i} + \sum p_i k_{o,i}}{K} - A \\
  &= \frac{K_d}{K}\,(W_d - A) + \frac{K_o}{K}\,(W_o - A)
   = \frac{K_d}{K}\,E_d + \frac{K_o}{K}\,E_o
\end{aligned}
$$

Kertominen kWh-osuudella riittää, koska $E$ on kulutuksen suhteen lineaarinen eikä $A$ riipu kulutuksesta lainkaan. Laitteen osuus kokonaiskulutusvaikutuksesta on siis $E_d K_d / K$ (€/kWh) ja euroina **$E_d K_d$**; euro-osuudet summautuvat täsmälleen ($E K = \sum E_d K_d$). Suhteellinen osuus koko kulutusvaikutuksesta on sama asia prosentteina:

$$
\text{osuus-\%} = \frac{E_d K_d}{E K} \times 100
\quad (\text{summautuu } 100\,\text{\%:iin})
$$

**Tarkka tapa ilman uutta koodia:** lisää integraatio **toisen kerran** samalla hintalähteellä, ALV-asetuksella ja hinnan tarkkuudella ja valitse sen kulutussensoriksi laitteen oma energiamittari. Toinen lisäys laskee laitteelle suoraan $E_d$:n ja $W_d$:n; samalla kokoonpanolla lisäykset jakavat yhden hintavälimuistin. Saman nimen takia toisen lisäyksen entiteettitunnukset saavat `_2`-päätteen (nimeä ne tarvittaessa uudelleen kohdassa *Asetukset → Laitteet ja palvelut → Anturit*). Alla oleva esimerkki olettaa hinnan yksiköksi `€/kWh`.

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
      - name: "Laitteen osuus kulutusvaikutuksesta (%)"
        unique_id: laite_osuus_prosentteina
        unit_of_measurement: "%"
        state: >
          {% set e = states('sensor.kulutusvaikutus_consumption_effect_current_month') | float(0) %}
          {% set k = state_attr('sensor.kulutusvaikutus_weighted_average_price_current_month', 'period_kwh') | float(0) %}
          {% set ed = states('sensor.kulutusvaikutus_consumption_effect_current_month_2') | float(0) %}
          {% set kd = state_attr('sensor.kulutusvaikutus_weighted_average_price_current_month_2', 'period_kwh') | float(0) %}
          {{ (100 * ed * kd / (e * k)) | round(1) if k > 0 and e * k != 0 else 0 }}
```

Kuluvan päivän luku: vaihda `current_month` → `current_day`. Päättyneen kuukauden tarkistus laskulle: käytä laitelisäyksen kuukausianturin attribuutteja `previous_month_effect` ja `previous_month_kwh` samaan tapaan.

**Esimerkki** (kuukausi, $K = 900$ kWh, $E = -0{,}80$ c/kWh):

| Erä | kWh | $E_d$ | Osuus (`€/kWh`) | Euroina | Osuus koko efektistä |
|---|---|---|---|---|---|
| Ilmalämpöpumppu | 200 | −3,00 c/kWh | −0,00667 | −6,00 € | 83,3 % |
| Muu kulutus | 700 | −0,17 c/kWh | −0,00133 | −1,20 € | 16,7 % |
| Yhteensä | 900 | −0,80 c/kWh | −0,00800 | −7,20 € | 100 % |

**Varoitukset:**
- Laitteella pitää olla oma kumulatiivinen energiamittari (`kWh`/`Wh`, `device_class: energy`), ja sen kulutuksen on oltava kokonaismittarin kulutuksen osajoukko – päällekkäinen mittaus laskee saman kWh:n kahdesti.
- Molemmilla lisäyksillä sama hinnan tarkkuus ja ALV-asetus, muuten $A$ ja $W$ eivät ole vertailukelpoisia.
- Ei takautuvaa täydennystä: kesken kuukautta tehty toinen lisäys kattaa vähemmän jaksoja, joten perusta lisäykset samana päivänä tai katso lukuja vasta seuraavasta täydestä kuukaudesta.
- Jos hinnan yksikkö on `c/kWh`, myös laitekohtaiset luvut ovat sentteinä: vaihda mallipohjan `unit_of_measurement` ja jaa eurosumma sadalla.
- Prosenttiosuus on eurosummien suhde ($E_d K_d / (E K)$), ei hintojen suhde. Se on epämääräinen, kun kuukauden koko efektin eurosumma $E K$ on lähellä nollaa (laitteet kumoavat toisensa), ja voi ylittää 100 %, jos muu kulutus pienentää efektin eurosummaa eri suuntaan. Jos laite ja koko järjestelmä vaikuttavat eri suuntiin, prosentti on negatiivinen. Mallipohja palauttaa `0`, jos $E K$ on nolla.

## Vertailu pörssisähkösopimukseen

Merkitään lisäksi $b$ = hybridisopimuksen perushinta ja $m$ = pörssisopimuksen marginaali:

$$
\begin{aligned}
\text{hybridi:}\quad &(b + E)K &&\text{(laskulla perushinta + kulutusvaikutusrivi)} \\
\text{pörssi:}\quad &(m + W)K = (m + A + E)K \\
\text{ero:}\quad &(b + E)K - (m + A + E)K = (b - m - A)K
\end{aligned}
$$

Kaksi seurausta:

1. **Laskulla kulutusvaikutusrivi on $E K$** – juuri se eurosumma, jonka anturit antavat (`consumption_effect_<jakso>` × `period_kwh`), esim. −0,80 c/kWh × 900 kWh = **−7,20 €**.
2. **Sopimusten välisessä erossa $E$ kumoutuu.** Hybridi on pörssisopimusta halvempi täsmälleen silloin, kun $b < m + A$. Oma ajoitus vaikuttaa samalla tavalla kummassakin sopimuksessa, joten ajoituksella tienattu euro on sama kummassa tahansa – kulutusvaikutus kertoo *miten hyvin ajoitit*, ei *kumpi sopimus on halvempi*.

**Esimerkki** (900 kWh): $A = 3{,}99$ c/kWh, $E = -0{,}80$ c/kWh → $W = 3{,}19$ c/kWh; hybridi $b = 4{,}99$ c/kWh → 4,19 c/kWh; pörssi $m = 0{,}24$ c/kWh → 3,43 c/kWh; ero 0,76 c/kWh = **6,84 €** hybridin tappioksi, kun taas ajoitus tuotti 7,20 € hyödyn kummassakin sopimuksessa.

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

**Mitä vertailu ei mallinna:** siirto, sähkövero, perusmaksut ja muut kiinteät erät ovat molemmilla puolilla samat, joten ne jätetään erotuksesta pois ja lisätään erikseen laskun kokonaissummaa varten. Perushinta $b$ ja marginaali $m$ ovat sopimuskohtaisia tietoja, eivät integraation asetuksia. Vertailu olettaa saman kulutuksen molemmissa sopimuksissa.

## Template-anturit käyttöliittymästä

Edellä olevat mallipohjat voi tehdä myös ilman YAML-muokkausta. Mallipohja-apuohjelma luo aina yhden anturin, joten toista vaiheet jokaiselle anturille:

1. *Asetukset → Laitteet ja palvelut → Apuohjelmat* → **Luo apuohjelma** → **Mallipohja** → **Mallipohja-anturi** (*Template → Template sensor*).
2. Anna anturille nimi, esim. *Laitteen osuus kulutusvaikutuksesta*.
3. Liitä **Tila**-kenttään mallipohja sellaisenaan – myös `{% set %}`-rivit käyvät. YAML-esimerkin `name`, `unique_id` ja `unit_of_measurement` korvautuvat lomakkeen kentillä.
4. Aseta **Mittayksikkö** esimerkin mukaan: `€/kWh`, `EUR` tai `%`. Älä valitse laiteluokkaa (*device class*); jos lomake tarjoaa tilaluokkaa (*state class*), valitse *Measurement*.

Apuohjelma tallentuu Home Assistantin omaan tallennustilaan ja säilyy uudelleenkäynnistyksen yli. Se näkyy samassa listassa kuin `configuration.yaml`-tiedostoon kirjoitetut mallipohjat, ja sen voi poistaa tai muokata samasta valikosta.
