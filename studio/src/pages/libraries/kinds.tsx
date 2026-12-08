import { Clapperboard, Film, Music, Tv, type LucideIcon } from "lucide-react";

import type { LibraryKind } from "../../api/libraries";

export const KIND_ICONS: Record<LibraryKind, LucideIcon> = {
  movies: Film,
  shows: Tv,
  music: Music,
  videos: Clapperboard,
};
