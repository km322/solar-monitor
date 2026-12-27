/** What Home's picture shows at a moment, from what the app knows: sun, moon, clouds, season and how much power flows. */

import { isNum } from "../format.js";

const RAD = Math.PI / 180;
const LATITUDE = 37 * RAD;
/** What a panel makes in full sun, in kW. */
const PANEL_KW = 0.32;
/** The sun moves on in steps of this many seconds. */
const SUN_STEP_S = 600;
/** From this height of the sun (degrees) on, the panels tell of clouds. */
const TELLING = 8;
/** At this height of the sun the night begins. */
const NIGHT = -5.5;
/** The clouds when nothing tells of them, and the most that a night shows. */
const FAIR = 0.25;
const NIGHT_CLOUDS = 0.5;
/** A new moon, and the time from one to the next, in seconds. */
const NEW_MOON = Date.UTC(2000, 0, 6, 18, 14) / 1000;
const MONTH_S = 29.530588853 * 86400;
const SEASONS = ["winter", "spring", "summer", "autumn"];
/** The picture without readings. */
const STILL = { sun: { height: 20, x: 0.3 }, clouds: 0.75, moon: 0, glint: 0, lit: 0 };

const steps = (value, limits) => limits.filter((limit) => value > limit).length;

/**
 * The sun's height in degrees, and its way through the picture: x is 0.2 at sunrise and 0.76 at sunset. midnight: the start
 * of the home's day, so that it is right in a browser in another time zone too.
 */
export function sunAt(ts, midnight = new Date(ts * 1000).setHours(0, 0, 0, 0) / 1000) {
  const date = new Date(midnight * 1000);
  const year = date.getFullYear();
  const day = (Date.UTC(year, date.getMonth(), date.getDate()) - Date.UTC(year, 0, 0)) / 86400000;
  const winter = Math.max(...[0, 6].map((month) => new Date(year, month).getTimezoneOffset()));
  const hour = (ts - midnight) / 3600 - (winter - date.getTimezoneOffset()) / 60;
  const tilt = -23.44 * RAD * Math.cos((2 * Math.PI * (day + 10)) / 365);
  const turn = 15 * RAD * (hour - 12);
  const height = Math.asin(Math.sin(LATITUDE) * Math.sin(tilt) + Math.cos(LATITUDE) * Math.cos(tilt) * Math.cos(turn)) / RAD;
  return { height, x: 0.48 + (0.28 * turn) / Math.acos(-Math.tan(LATITUDE) * Math.tan(tilt)) };
}

/** 0 new, 0.5 full. */
export const moonAt = (ts) => (Math.round(((ts - NEW_MOON) / MONTH_S) * 30) / 30) % 1;

/** The clouds that a power (kW) tells of, from 0 to 1 in steps of a quarter; null while the sun is too low. */
function cloudsFrom(kw, { height }, panels) {
  if (height <= TELLING || !isNum(kw) || !panels) return null;
  const share = kw / (panels * PANEL_KW * Math.sin(height * RAD));
  return Math.round(4 * Math.min(1, Math.max(0, (0.65 - share) / 0.5))) / 4;
}

/** The clouds now, or the last ones that today's measured hours tell of. */
function cloudsAt({ state, now, solar_kw: kw }, hours, panels) {
  const sun = sunAt(now, hours[0]?.start);
  if (state === "resting" && isNum(kw) && sun.height > TELLING) return 1;
  const past = hours.filter((hour) => hour.has_data && !hour.filled && hour.end <= now).reverse();
  const known = [cloudsFrom(kw, sun, panels), ...past.map(({ production, start, end }) => cloudsFrom((production * 3600) / (end - start), sunAt((start + end) / 2, hours[0].start), panels))];
  return known.find(isNum) ?? FAIR;
}

/** The moment in a word, for the icon of the status line. */
function lookOf({ height, x }, clouds) {
  if (height < NIGHT) return "night";
  if (clouds > 0.5) return "cloudy";
  if (height < TELLING) return x < 0.48 ? "sunrise" : "sunset";
  return clouds === 0.5 ? "partly" : "sunny";
}

/** now: /api/now, as stored. hours: today's bars. panels: how many can make power, 0 when that is not known. */
export function momentOf(now, hours, panels) {
  const season = SEASONS[Math.floor((new Date(now.now * 1000).getMonth() + 1) / 3) % 4];
  if (now.state === "offline" || now.state === "waiting") return { look: now.state, season, ...STILL };
  let sun = sunAt(Math.round(now.now / SUN_STEP_S) * SUN_STEP_S, hours[0]?.start);
  if (sun.height < -14) sun = { height: -14, x: 0.48 };
  const night = sun.height < NIGHT;
  const clouds = Math.min(cloudsAt(now, hours, panels), night ? NIGHT_CLOUDS : 1);
  return {
    look: lookOf(sun, clouds),
    season,
    sun,
    clouds,
    moon: moonAt(now.now),
    glint: now.state === "producing" && panels ? steps(now.solar_kw / (panels * PANEL_KW), [0.1, 0.3, 0.55]) : 0,
    lit: isNum(now.home_kw) ? 1 + steps(now.home_kw, [0.6, 1.5]) : 2,
  };
}
