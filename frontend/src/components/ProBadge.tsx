export function ProBadge({ size = "sm" }: { size?: "sm" | "md" }) {
  return <span className={`pro-badge pro-${size}`}>PRO</span>;
}
