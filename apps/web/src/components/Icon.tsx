// Line icons of the final design, drawn on a 20×20 grid.
const PATHS = {
  list: 'M4 5.5h12M4 10h12M4 14.5h8',
  db: 'M4 5c0-1.4 2.7-2.5 6-2.5s6 1.1 6 2.5-2.7 2.5-6 2.5S4 6.4 4 5Zm0 0v10c0 1.4 2.7 2.5 6 2.5s6-1.1 6-2.5V5M4 10c0 1.4 2.7 2.5 6 2.5s6-1.1 6-2.5',
  chat: 'M3.5 4.5h13v9h-7l-3.5 3v-3H3.5Z',
  plus: 'M10 4v12M4 10h12',
  out: 'M8 4.5H4.5v11h11V12M11.5 3.5h5v5M16.5 3.5 9.5 10.5',
  layers: 'm10 3 7 3.5-7 3.5-7-3.5Zm-7 7 7 3.5 7-3.5M3 13.5 10 17l7-3.5',
  clock: 'M10 3a7 7 0 1 0 0 14 7 7 0 0 0 0-14Zm0 3.5V10l2.5 1.5',
  search: 'M9 4a5 5 0 1 0 0 10A5 5 0 0 0 9 4Zm3.7 8.7L16.5 16.5',
  next: 'm8 5 5 5-5 5',
  prev: 'm12 5-5 5 5 5',
  doc: 'M5.5 3h6L15 6.5V17h-9.5Zm6 0v3.5H15M8 10h4.5M8 13h4.5',
  mail: 'M3 5h14v10H3Zm0 .5 7 5.5 7-5.5',
  sheet: 'M3.5 4h13v12h-13Zm0 4h13M3.5 12h13M8 4v12',
  draw: 'M4 16 14.5 5.5l2 2L6 18l-2.5.5ZM12.5 7.5l2 2',
  down: 'M10 4v8m-3.5-3.5L10 12l3.5-3.5M4 15.5h12',
  close: 'm5.5 5.5 9 9m0-9-9 9',
  check: 'm4.5 10.5 3.5 3.5 7.5-8',
} as const

export type IconName = keyof typeof PATHS

export function Icon({ name }: { name: IconName }) {
  return (
    <svg className="icon" viewBox="0 0 20 20" aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  )
}
