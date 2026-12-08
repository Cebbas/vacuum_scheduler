# Vacuum Scheduler

Listbyggda städpass per profil (Normal/Semester) som styr en Roborock-dammsugare
via segment-städning. Ett pass triggas av **närvaro, inte klockslag**: när
huset varit tomt en stund körs passets rum, med det antal varv och det
dammsug/mopp-läge du valt. Byggd i två delar:

1. **`custom_components/vacuum_scheduler/`** – riktig HA-integration. Lagrar
   rum (segment-ID ↔ namn) och pass (Normal/Semester) i `.storage`, lyssnar på
   en närvaroentitet och startar `vacuum.send_command app_segment_clean` när
   huset varit tomt i `away_delay_minutes`.
2. **`custom_components/vacuum_scheduler/www/vacuum-scheduler-card.js`** –
   listbyggaren (vanilla JS, ingen byggkedja): klicka på ett pass för att
   välja rum, antal varv och läge. Integrationen serverar filen själv och
   pinnar den som en egen flik i sidomenyn – inget manuellt kopierings- eller
   resurssteg behövs.

## Installation

Kräver Home Assistant 2024.7 eller senare.

1. Installera filerna på ett av två sätt:
   - **Via HACS:** öppna HACS → menyn med tre punkter → **Anpassade
     repositories**. Lägg till `https://github.com/Cebbas/vacuum_scheduler`
     med typen **Integration**, sök sedan upp Vacuum Scheduler och ladda ner.
   - **Manuellt:** kopiera `custom_components/vacuum_scheduler/` till
     `<config>/custom_components/vacuum_scheduler/`.
2. Starta om Home Assistant.
3. **Inställningar → Enheter & tjänster → Lägg till integration → Vacuum
   Scheduler.**
   - Välj din `vacuum.*`-entitet.
   - Välj en **närvaroentitet** – t.ex. `zone.home` (antal hemma), en
     `person.*`, `device_tracker.*`, `group.*`, `binary_sensor.*` eller
     `input_boolean.*`. "Ingen hemma" tolkas generiskt: för `zone.*` betyder
     det att antalet är 0, för övriga att state är `not_home`/`off`/`away`.
   - Ange hur många minuter huset ska vara tomt innan ett pass startar
     (standard: 10 min) – så en snabb sopsortering inte triggar städning.
   - Valfritt: välj en `input_boolean` (t.ex. `input_boolean.semester_lage`)
     som styr vilken profil (Normal/Semester) som är aktiv.
   - Ange hur många dagar det ska gå mellan semesterpassen (standard: 1, alltså
     varje dag).
   - Valfritt, krävs för moppning: välj Roborock-integrationens
     select-entitet **Städläge** (Cleaning mode). Saknar din modell den väljer
     du **Moppintensitet** (Mop intensity) i stället.
   - Nästa steg: lista dina rum som `segment_id,namn` – en rad per rum.

     **Så hittar du segment-ID:n:** kör åtgärden `roborock.get_maps` på din
     `vacuum`-entitet under **Utvecklarverktyg → Åtgärder**. Svaret listar
     rummen med ID och namn för varje karta.

   - Efter installation kan du ändra dammsugare/närvaroentitet/väntetid/
     profilväxlare/rum via **Inställningar → Enheter & tjänster → Vacuum
     Scheduler → Konfigurera**.

4. Klart. Listbyggaren dyker upp som **"Vacuum Scheduler" i sidomenyn**
   direkt efter att integrationen har laddats (ingen `www/`-kopiering, ingen
   Lovelace-resurs, inget kort att leta upp/lägga till manuellt). Klicka
   **+ Nytt pass**, välj rum, varv och läge – sparas direkt.

   Om fliken inte syns i sidomenyn direkt: kolla under **Inställningar →
   Sidomeny → Redigera sidomeny** — den kan ha hamnat i "dolda objekt" (samma
   sak händer för alla nya integrationers paneler). Dra upp den, eller starta
   om HA en gång till om den inte listas alls.

   Vill du ändå kunna lägga in listbyggaren som ett vanligt kort i en
   dashboard (t.ex. bredvid andra kort) går det också, med samma
   `type: custom:vacuum-scheduler-card` som tidigare — men resursen behöver
   inte registreras manuellt, integrationen sköter det.

## Vad integrationen gör – och inte gör

Den **bygger och sparar pass, och kör dem ett i taget när huset varit tomt
tillräckligt länge**. Den pausar inte dammsugaren när du kommer hem, men den
startar inga nya varv eller pass så länge någon är hemma. Vill du att den ska
avbryta och åka hem till dockan lägger du till en vanlig automation:

```yaml
automation:
  - alias: "Dammsugare - avbryt vid hemkomst"
    trigger:
      - trigger: numeric_state
        entity_id: zone.home
        above: 0
    condition:
      - condition: state
        entity_id: vacuum.din_dammsugare
        state: cleaning
    action:
      - action: vacuum.pause
        target:
          entity_id: vacuum.din_dammsugare
      - delay: "00:01:30"
      - action: vacuum.return_to_base
        target:
          entity_id: vacuum.din_dammsugare
```

Någon automation för att återuppta behövs inte: ett avbrutet pass räknas inte
som klart, utan körs om från början nästa gång huset varit tomt. **Har du en
äldre "återuppta vid ny frånvaro"-automation bör du ta bort den**, annars städas
rummen två gånger. Pausen i automationen ovan är viktig: det är den som visar
att städningen avbröts och inte blev klar.

## Pausa schemat när någon är hemma

Närvaron märker bara av personer som spåras i Home Assistant. För barn, gäster
och andra utan spårad mobil använder du vanliga hjälpare:

1. Skapa en under **Inställningar → Enheter & tjänster → Hjälpare → Skapa
   hjälpare → Växla**, till exempel "Någon är hemma". Har du redan en för
   gäster går den lika bra.
2. Välj den under **Konfigurera** på Vacuum Scheduler, i fältet **Städa inte när
   någon av dessa är på**. Du kan välja flera.

Så länge någon av dem är på startar inga pass, och ett varv som redan pågår körs
klart. När alla är av räknas väntetiden om från början. Går en hjälpare inte att
läsa av, till exempel för att den tagits bort, pausas schemat också. Panelen
visar vad som pausar.

## Zoner

En zon är en rektangel på kartan, till exempel under matbordet:

1. Tryck **Ny zon** i panelen och ge den ett namn.
2. Skicka dammsugaren till ett hörn från Roborock-appen och tryck **Hämta**.
3. Gör likadant i hörnet snett emot och spara. Koordinaterna går också att
   skriva in för hand.

Zonen går sedan att välja i passen, ensam eller ihop med rum. Rummen städas
först och zonerna därefter. Görs kartan om i Roborock-appen behöver zonerna
mätas in på nytt.

## Testa ett pass direkt

Öppna passet i panelen och tryck **Kör nu**, eller anropa tjänsten:

```yaml
action: vacuum_scheduler.run_block_now
data:
  profile: normal
  block_id: "a1b2c3d4"
```

`block_id` hittar du i attributen på
`sensor.vacuum_scheduler_normal_schedule` (`blocks`-listan).

`run_block_now` ignorerar både närvaro och spärren mot dubbelstädning.

## Så fungerar passen

- **Ett i taget** – nästa varv eller pass startar först när dammsugaren stått
  i dockan i 5 minuter. Korta dockningar för mopptvätt eller tömning räknas
  alltså inte som klart. Måste den ladda mitt i ett pass tolkas det däremot som
  att passet är klart.
- **En gång per dag** – varje pass körs högst en gång per dag, och ett rum som
  redan städats under dagen hoppas över i senare pass.
- **Avbrutna pass** – pausas städningen utan att återupptas, eller går
  dammsugaren i fel, körs passet om nästa gång huset blir tomt.
- **Semester** – semesterpass körs med det intervall du valt. Är huset tomt
  flera dagar i rad startar de klockan 10.
- **Upptagen dammsugare** – städar den redan eller är otillgänglig görs ett
  nytt försök var 5:e minut så länge huset är tomt.
- **Läge** – valt läge ställs in på dammsugaren innan passet startar, via
  Städläge eller moppintensitet och sugeffekt. Är ingen av entiteterna vald
  körs pass med mopp med dammsugarens aktuella inställningar och en varning loggas.
- **Felnotis** – går dammsugaren in i `error` skapas en notis i Home Assistant.

## Att verifiera på din egen maskin

- Testkör ett rum i taget med `run_block_now` och se att rätt rum städas.
- Testkör ett pass i läget Mopp och ett i Bägge.

## Utveckling

```sh
pip install -r requirements_test.txt
pytest
```

## Licens

[MIT](LICENSE)
