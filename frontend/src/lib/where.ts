/** True only in the program that runs by itself inside the phone (phone/build.py). Decided when it is built, so
 * on the computer nothing of it ever runs. */
export const PHONE = process.env.NEXT_PUBLIC_GOLDSEEKER_PHONE === "1";

/** The folder of the page on its host. Empty on the computer. */
export const BASE = process.env.NEXT_PUBLIC_GOLDSEEKER_BASE ?? "";
