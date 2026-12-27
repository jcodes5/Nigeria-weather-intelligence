// Major cities used for map labels and the accessible "values at major cities"
// table. Coordinates are copied from the repository's validated gazetteer
// dataset (datasets/geography/nigeria_places.json, Natural Earth / curated).

export interface MajorCity {
  name: string;
  lat: number;
  lon: number;
  state: string;
}

export const MAJOR_CITIES: MajorCity[] = [
  { name: "Lagos", lat: 6.4452, lon: 3.3896, state: "Lagos" },
  { name: "Abuja", lat: 9.0579, lon: 7.4951, state: "FCT" },
  { name: "Kano", lat: 12.0022, lon: 8.592, state: "Kano" },
  { name: "Ibadan", lat: 7.3775, lon: 3.947, state: "Oyo" },
  { name: "Port Harcourt", lat: 4.8156, lon: 7.0498, state: "Rivers" },
  { name: "Kaduna", lat: 10.5105, lon: 7.4165, state: "Kaduna" },
  { name: "Maiduguri", lat: 11.8333, lon: 13.151, state: "Borno" },
  { name: "Enugu", lat: 6.4402, lon: 7.4943, state: "Enugu" },
  { name: "Jos", lat: 9.8965, lon: 8.8583, state: "Plateau" },
  { name: "Benin City", lat: 6.335, lon: 5.627, state: "Edo" },
  { name: "Sokoto", lat: 13.0059, lon: 5.2476, state: "Sokoto" },
  { name: "Calabar", lat: 4.9757, lon: 8.3417, state: "Cross River" },
];
