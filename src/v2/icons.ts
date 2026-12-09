// Line icons for the capsule and control panel (24 px grid, stroke = currentColor unless a colour is passed).
const s = (inner: string, c = "currentColor") => `<svg viewBox="0 0 24 24" fill="none" stroke="${c}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${inner}</svg>`;
export const I = {
  wifi: (c?: string) => s(`<path d="M2 8.5a15 15 0 0 1 20 0M5.5 12a10 10 0 0 1 13 0M9 15.5a5 5 0 0 1 6 0"/><circle cx="12" cy="19" r="1.4" fill="${c ?? "currentColor"}"/>`, c),
  nas: (c?: string) => s(`<rect x="4" y="3.5" width="16" height="7" rx="2"/><rect x="4" y="13.5" width="16" height="7" rx="2"/><circle cx="8" cy="7" r=".9"/><circle cx="8" cy="17" r=".9"/>`, c),
  radar: (c?: string) => s(`<circle cx="12" cy="12" r="1.6" fill="${c ?? "currentColor"}"/><path d="M7.8 7.8a6 6 0 0 0 0 8.4M16.2 7.8a6 6 0 0 1 0 8.4M4.9 4.9a10 10 0 0 0 0 14.2M19.1 4.9a10 10 0 0 1 0 14.2"/>`, c),
  cam: (c?: string) => s(`<path d="M4 8h3l1.5-2h7L17 8h3v11H4z"/><circle cx="12" cy="13.5" r="3.2"/>`, c),
  lamp: (c?: string) => s(`<path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2.1h5c0-.9.4-1.6 1-2.1A6 6 0 0 0 12 3z"/>`, c),
  moon: (c?: string) => s(`<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>`, c),
  tick: (c = "#000") => s(`<path d="M6 12.5l4 4L18 8.5"/>`, c),
  timer: (c?: string) => s(`<circle cx="12" cy="13" r="8"/><path d="M12 9v4l2.5 2M9 2h6"/>`, c),
};
export const GREEN = "#30d158", AMBER = "#ffd60a", RED = "#ff6961", GREY = "#636366";
