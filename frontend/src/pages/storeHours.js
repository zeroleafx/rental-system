const openingHour = 11;
const closingHour = 19;

export const openingTime = `${openingHour}:00`;
export const closingTime = `${closingHour}:00`;

export const storeHours = `週二至週日 ${openingHour}:00–${closingHour}:00，週一公休`;

export function isStoreClosed(date) {
  // The date picker supplies a calendar date in Taiwan, regardless of the browser's zone.
  return new Date(`${date}T00:00:00Z`).getUTCDay() === 1;
}
