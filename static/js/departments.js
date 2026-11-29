// QASALO: department metadata and UI shortcuts (no hardcoded operational numbers).

const ICON_ATTR =
  'viewBox="0 0 24 24" fill="none" stroke="#14204a" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"';

const ICONS = {
  research:
    `<svg ${ICON_ATTR}><circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/></svg>`,
  acquisitions:
    `<svg ${ICON_ATTR}><path d="M3.5 11L12 4l8.5 7"/><path d="M5.5 10v9.5h13V10"/><path d="M10 19.5v-5h4v5"/></svg>`,
  outreach:
    `<svg ${ICON_ATTR}><rect x="3.5" y="5.5" width="17" height="13" rx="2.5"/><path d="M4 7.5l8 6 8-6"/></svg>`,
  seller:
    `<svg ${ICON_ATTR}><circle cx="9" cy="8.5" r="3.2"/><path d="M3.5 19c.5-3.4 2.8-5 5.5-5s5 1.6 5.5 5"/><path d="M16 6.5a3 3 0 010 5.5"/><path d="M18 14.5c1.6.6 2.6 2 3 4.5"/></svg>`,
  contracts:
    `<svg ${ICON_ATTR}><path d="M6 3.5h8l4 4V20.5H6z"/><path d="M14 3.5v4h4"/><path d="M9 12h6M9 15.5h6"/></svg>`,
  disposition:
    `<svg ${ICON_ATTR}><path d="M4 18.5V10l5-3 4 3 7-4v12.5z"/><path d="M4 18.5h16"/></svg>`,
  approvals:
    `<svg ${ICON_ATTR}><circle cx="12" cy="12" r="8.5"/><path d="M8 12.5l3 3 5-6"/></svg>`,
  reports:
    `<svg ${ICON_ATTR}><path d="M4.5 19.5h15"/><path d="M7 19.5V12M12 19.5V6.5M17 19.5v-5"/></svg>`,
  settings:
    `<svg ${ICON_ATTR}><circle cx="12" cy="12" r="3"/><path d="M12 3.5v2.2M12 18.3v2.2M3.5 12h2.2M18.3 12h2.2M6 6l1.6 1.6M16.4 16.4L18 18M18 6l-1.6 1.6M7.6 16.4L6 18"/></svg>`,
  search:
    `<svg ${ICON_ATTR}><circle cx="11" cy="11" r="6.5"/><path d="M16 16l4.5 4.5"/></svg>`
};

const DEPARTMENTS = [
  {
    id: "research",
    name: "Research",
    desc: "Parcel and market research",
    color: "var(--blue)",
    icon: ICONS.research
  },
  {
    id: "acquisitions",
    name: "Acquisitions",
    desc: "Evaluating and buying land",
    color: "var(--mint)",
    icon: ICONS.acquisitions
  },
  {
    id: "outreach",
    name: "Outreach",
    desc: "First contact with owners",
    color: "var(--peach)",
    icon: ICONS.outreach
  },
  {
    id: "seller",
    name: "Seller Relations",
    desc: "Conversations and follow-ups",
    color: "var(--coral)",
    icon: ICONS.seller
  },
  {
    id: "contracts",
    name: "Contracts",
    desc: "Offers, paperwork, closings",
    color: "var(--lavender)",
    icon: ICONS.contracts
  },
  {
    id: "disposition",
    name: "Disposition",
    desc: "Marketing and selling parcels",
    color: "var(--teal)",
    icon: ICONS.disposition
  }
];

// Shortcuts
const SHORTCUTS = [
  { label: "Approvals", color: "var(--mint)",     icon: ICONS.approvals },
  { label: "Reports",   color: "var(--blue)",     icon: ICONS.reports },
  { label: "Search",    color: "var(--lavender)", icon: ICONS.search },
  { label: "Settings",  color: "var(--peach)",    icon: ICONS.settings }
];
