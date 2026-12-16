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

## Vad integrationen gör

Den **bygger och sparar pass, och kör dem ett i taget när huset varit tomt
tillräckligt länge**, i den ordning de står i panelen. Dra i handtaget till
vänster om ett pass för att flytta det (eller markera handtaget och använd
piltangenterna). Ett pass som avbröts halvvägs går alltid först. Kommer någon hem mitt i ett pass avbryts städningen och
dammsugaren åker till dockan. Nästa gång huset varit tomt fortsätter passet där
det var: färdiga rum hoppas över, och i rummet som avbröts körs de varv som var
kvar. Hur många varv den hann räknas ut från Roborocks sensor *Städförlopp*
(procent), och avrundas nedåt så att inget varv hoppas över. Utan den sensorn
görs rummet om med alla sina varv. Panelen visar vilket rum som städas och hur
långt det har kommit, batterinivån, en nedräkning tills passet startar och när
den laddar mellan två rum. Medan den städar visas kartan. Kommer någon hem när dammsugaren redan är tillbaka i
dockan och bara laddar räknas rummet som klart. Det gäller även om ni inte går
förrän nästa dag. Pass som du startat själv avbryts
inte.

Vill du att dammsugaren ska köra klart det pågående rummet i stället stänger du
av **Avbryt och åk till dockan när någon kommer hem** under Konfigurera.

Egna automationer som pausar eller återupptar dammsugaren vid hemkomst behövs
inte. **Ta bort dem om du har några**, annars kan de krocka med schemat.

## Pausa schemat när någon är hemma

Närvaron märker bara av personer som spåras i Home Assistant. För barn, gäster
och andra utan spårad mobil använder du vanliga hjälpare:

1. Skapa en under **Inställningar → Enheter & tjänster → Hjälpare → Skapa
   hjälpare → Växla**, till exempel "Någon är hemma". Har du redan en för
   gäster går den lika bra.
2. Välj den under **Konfigurera** på Vacuum Scheduler, i fältet **Städa inte när
   någon av dessa är på**. Du kan välja flera.

Så länge någon av dem är på startar inga pass. Slås en på mitt i ett pass avbryts
det, precis som när någon kommer hem. När alla är av räknas väntetiden om från
början. Går en hjälpare inte att läsa av, till exempel för att den tagits bort,
pausas schemat också. Panelen visar vad som pausar.

## Zoner

En zon är en rektangel på kartan, till exempel under matbordet:

1. Öppna fliken **Zoner** i panelen, tryck **Ny zon** och ge den ett namn.
2. Välj våning om dammsugaren har flera kartor.
3. Dra över kartan för att rita zonen. Flytta den genom att dra i rutan, och
   ändra storlek i hörnen. Spara.

Zonen går sedan att välja i passen, ensam eller ihop med rum. Rummen städas
först och zonerna därefter. En zon på en annan våning än den dammsugaren står på
hoppas över. Görs kartan om i Roborock-appen behöver zonerna ritas på nytt.

Kartorna hämtas från Home Assistants Roborock-integration. Går de inte att hämta
för din modell anger du i stället två motstående hörn, som kan läsas av från
dammsugarens position.

## Batteri

Under fliken **Inställningar** väljer du hur batteriet styr väntan mellan rummen.

- **Skicka ut direkt när batteriet är över** (80 %) – är batteriet över gränsen
  när dammsugaren kommer tillbaka åker den vidare så fort den tömt behållaren och
  bara laddar, i stället för att stå 5 minuter i dockan. Det läses av från
  Roborocks sensorer *Batteri* och *Status*.
- **Ladda först när batteriet är under** (25 %) och **Ladda upp till** (35 %) –
  är batteriet för lågt före nästa rum eller zon väntar den i dockan tills det
  laddats upp. Kommer någon hem under tiden avbryts passet som vanligt.

## Stänga av ett rum tillfälligt

Är det mycket framme på golvet i ett rum stänger du av det under fliken **Rum**.
Det hoppas då över i alla pass, även med **Kör nu**, tills du slår på det igen.
Stängs rummet av medan det städas körs det klart. Zoner påverkas
inte, så ta bort en zon i rummet ur passet om den också ska hoppas över.

När ett rum varit avstängt i 3 dagar kommer en notis klockan 10. Den visas i Home
Assistant, och på mobilen om du väljer den under **Konfigurera → Skicka även
notiser till**. Samma val gäller notisen när dammsugaren rapporterar fel.

På mobilen visar notiserna kartan över våningen dammsugaren är på. Under
**Konfigurera → Bild i notiserna** kan du välja ingen bild, eller skriva in en egen
adress, t.ex. `/local/staddis.jpg` för en bild i mappen `www`.

När dagens schema är klart kommer en notis, en gång om dagen. Går alla hemifrån
igen senare och bara det som städas först varje gång körs, kommer ingen notis.

## Avancerat i ett pass

Öppna passet och tryck **Avancerat**:

- **Städa först varje gång alla gått hemifrån** – till exempel zonen framför
  dörren. Den städas först varje gång huset blir tomt, även om den redan är
  städad i dag och även om resten av passet redan är klart.
- **Städa först en gång om dagen** – städas först den första gången huset är
  tomt under dagen och görs sedan inte om förrän nästa dag.
- Båda städas före allt annat, även före ett annat pass som är kvar sedan igår.
  Därefter fortsätter dammsugaren där den var. Avbryts det som ska städas först
  görs alla dess varv om.
- **Börja om från början om dammsugaren inte kört på** – 3 dagar, 7 dagar eller
  aldrig. Har den inte städat alls på så länge, inte heller från Roborock-appen,
  börjar passet om i stället för att fortsätta. Standard är 3 dagar.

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

- **Ett rum i taget** – varje rum och zon körs för sig, så att det går att
  fortsätta efter ett avbrott. Alla varv i ett rum eller en zon görs i ett svep,
  som när du väljer 1–3 varv i Roborock-appen, utan att åka till dockan emellan. Nästa startar först när dammsugaren stått i dockan
  i 5 minuter. Korta dockningar för mopptvätt eller tömning räknas alltså inte
  som klart. Måste den ladda mitt i ett rum tolkas det däremot som att rummet är
  klart.
- **En gång per dag** – varje pass körs högst en gång per dag, och ett rum som
  redan städats på samma sätt under dagen hoppas över i senare pass. Ett
  moppass körs alltså även om rummet redan dammsugits, och tvärtom.
- **Avbrutna pass** – fortsätter med det som är kvar nästa gång huset är tomt.
  Är det en ny dag görs resten från igår först, och sedan dagens pass för de rum
  som inte redan städats under dagen. Panelen visar vad som är kvar. Har
  dammsugaren inte kört på 3 dagar börjar passet om, se Avancerat.
- **Semester** – semesterpass körs med det intervall du valt. Är huset tomt
  flera dagar i rad startar de klockan 10.
- **Upptagen dammsugare** – städar den redan eller är otillgänglig görs ett
  nytt försök var 5:e minut så länge huset är tomt.
- **Läge** – valt läge ställs in på dammsugaren innan passet startar, via
  Städläge eller moppintensitet och sugeffekt. Är ingen av entiteterna vald
  körs pass med mopp med dammsugarens aktuella inställningar och en varning loggas.
- **Sugkraft, moppintensitet och moppläge** – väljs per pass bland det
  dammsugaren erbjuder och ställs in före varje rum. "Som i appen" låter
  dammsugarens egen inställning vara.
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
