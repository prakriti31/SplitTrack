import {
  Home,
  Plane,
  Car,
  Utensils,
  Dumbbell,
  Gift,
  BookOpen,
  Music,
  Mountain,
  Coffee,
  Users,
  PartyPopper,
  ShoppingBag,
  Briefcase,
  Wallet,
  Heart,
  Film,
  type LucideIcon,
} from "lucide-react";

export const ICON_REGISTRY: Record<string, LucideIcon> = {
  home: Home,
  trip: Plane,
  car: Car,
  food: Utensils,
  gym: Dumbbell,
  gift: Gift,
  book: BookOpen,
  music: Music,
  outdoors: Mountain,
  coffee: Coffee,
  people: Users,
  party: PartyPopper,
  shopping: ShoppingBag,
  work: Briefcase,
  finance: Wallet,
  heart: Heart,
  movie: Film,
};

export const ICON_KEYS = Object.keys(ICON_REGISTRY);

export function GroupIcon({
  name,
  size = 20,
  className,
}: {
  name?: string | null;
  size?: number;
  className?: string;
}) {
  const Cmp = (name && ICON_REGISTRY[name]) || Users;
  return <Cmp size={size} strokeWidth={2} className={className} />;
}
