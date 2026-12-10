/** Countries offered next to a mobile number, Iran first (the default). */
export type Country = { code: string; flag: string; name: string };
export const COUNTRIES: Country[] = [
  { code: "98", flag: "🇮🇷", name: "ایران" }, { code: "93", flag: "🇦🇫", name: "افغانستان" }, { code: "964", flag: "🇮🇶", name: "عراق" },
  { code: "90", flag: "🇹🇷", name: "ترکیه" }, { code: "971", flag: "🇦🇪", name: "امارات" }, { code: "974", flag: "🇶🇦", name: "قطر" },
  { code: "968", flag: "🇴🇲", name: "عمان" }, { code: "965", flag: "🇰🇼", name: "کویت" }, { code: "966", flag: "🇸🇦", name: "عربستان" },
  { code: "973", flag: "🇧🇭", name: "بحرین" }, { code: "374", flag: "🇦🇲", name: "ارمنستان" }, { code: "995", flag: "🇬🇪", name: "گرجستان" },
  { code: "994", flag: "🇦🇿", name: "آذربایجان" }, { code: "992", flag: "🇹🇯", name: "تاجیکستان" }, { code: "49", flag: "🇩🇪", name: "آلمان" },
  { code: "44", flag: "🇬🇧", name: "انگلستان" }, { code: "33", flag: "🇫🇷", name: "فرانسه" }, { code: "31", flag: "🇳🇱", name: "هلند" },
  { code: "46", flag: "🇸🇪", name: "سوئد" }, { code: "47", flag: "🇳🇴", name: "نروژ" }, { code: "45", flag: "🇩🇰", name: "دانمارک" },
  { code: "41", flag: "🇨🇭", name: "سوئیس" }, { code: "43", flag: "🇦🇹", name: "اتریش" }, { code: "39", flag: "🇮🇹", name: "ایتالیا" },
  { code: "34", flag: "🇪🇸", name: "اسپانیا" }, { code: "1", flag: "🇺🇸", name: "آمریکا و کانادا" }, { code: "61", flag: "🇦🇺", name: "استرالیا" },
  { code: "7", flag: "🇷🇺", name: "روسیه" }, { code: "60", flag: "🇲🇾", name: "مالزی" }, { code: "86", flag: "🇨🇳", name: "چین" },
  { code: "91", flag: "🇮🇳", name: "هند" }, { code: "92", flag: "🇵🇰", name: "پاکستان" }, { code: "81", flag: "🇯🇵", name: "ژاپن" },
];

export const DEFAULT_CODE = "98";
const BY_LENGTH = [...COUNTRIES].sort((a, b) => b.code.length - a.code.length);

const LATIN = (text: string) => text.replace(/[۰-۹]/g, d => String("۰۱۲۳۴۵۶۷۸۹".indexOf(d))).replace(/[٠-٩]/g, d => String("٠١٢٣٤٥٦٧٨٩".indexOf(d)));
export const latinDigits = LATIN;

/** "+989120784457" → { code: "98", rest: "9120784457" } using the longest matching country code. */
export function splitPhone(value: string): { code: string; rest: string } {
  const digits = LATIN(value).replace(/\D/g, "");
  const hit = BY_LENGTH.find(country => digits.startsWith(country.code));
  return hit ? { code: hit.code, rest: digits.slice(hit.code.length) } : { code: DEFAULT_CODE, rest: digits };
}

/** Iranian numbers are shown the local way: +989120784457 → 09120784457. */
export function localPhone(phone: string | null | undefined): string {
  return phone && /^\+989\d{9}$/.test(phone) ? "0" + phone.slice(3) : phone || "";
}
