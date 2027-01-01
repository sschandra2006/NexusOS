import React from 'react';

export type OrbState = 'standby' | 'listening' | 'thinking' | 'acting' | 'stopped';

interface Props {
  state: OrbState;
  size?: number;
  amplitude?: number;
}

const STATE_PALETTE: Record<OrbState, { core: string; glow: string; ring: string; speed: string }> = {
  standby: {
    core: 'radial-gradient(circle at 35% 30%, #f87171 0%, #991b1b 42%, #18080a 88%)',
    glow: 'rgba(173, 36, 41, 0.34)',
    ring: 'rgba(255, 255, 255, 0.16)',
    speed: '12s',
  },
  listening: {
    core: 'radial-gradient(circle at 35% 30%, #fecaca 0%, #ef4444 45%, #3b0a0c 90%)',
    glow: 'rgba(239, 68, 68, 0.55)',
    ring: 'rgba(248, 113, 113, 0.52)',
    speed: '4.5s',
  },
  thinking: {
    core: 'radial-gradient(circle at 35% 30%, #fed7aa 0%, #d95f38 45%, #241008 90%)',
    glow: 'rgba(217, 95, 56, 0.45)',
    ring: 'rgba(251, 146, 60, 0.42)',
    speed: '3.2s',
  },
  acting: {
    core: 'radial-gradient(circle at 35% 30%, #fee2e2 0%, #dc2626 42%, #290708 88%)',
    glow: 'rgba(220, 38, 38, 0.62)',
    ring: 'rgba(255, 255, 255, 0.38)',
    speed: '2.6s',
  },
  stopped: {
    core: 'radial-gradient(circle at 35% 30%, #a1a1aa 0%, #3f3f46 48%, #101014 90%)',
    glow: 'rgba(107, 107, 117, 0.22)',
    ring: 'rgba(255, 255, 255, 0.12)',
    speed: '24s',
  },
};

export const NexusOrb: React.FC<Props> = ({ state, size = 180, amplitude = 0 }) => {
  const pal = STATE_PALETTE[state];
  const clampedAmp = Math.max(0, Math.min(1, amplitude));
  const scale = state === 'listening' ? 1 + clampedAmp * 0.12 : state === 'acting' ? 1.04 : 1;
  const innerSize = Math.round(size * 0.62);
  const ringSize = Math.round(size * 0.84);

  return (
    <div
      role="img"
      aria-label={`NEXUS orb ${state}`}
      className="relative inline-flex items-center justify-center select-none"
      style={{ width: size, height: size }}
    >
      {/* Ambient radial halo (pure CSS — zero WebGL software rendering overhead) */}
      <div
        className="absolute rounded-full pointer-events-none transition-all duration-300"
        style={{
          width: ringSize,
          height: ringSize,
          background: `radial-gradient(circle, ${pal.glow} 0%, transparent 72%)`,
          transform: `scale(${(scale * 1.18).toFixed(3)})`,
        }}
      />

      {/* Tilted orbital ring */}
      <svg
        width={size}
        height={size}
        viewBox="0 0 200 200"
        className="absolute inset-0 pointer-events-none nexus-orb-spin"
        style={{ animationDuration: pal.speed }}
      >
        <ellipse
          cx="100"
          cy="100"
          rx="84"
          ry="34"
          transform="rotate(-24 100 100)"
          fill="none"
          stroke={pal.ring}
          strokeWidth="1.4"
          strokeDasharray={state === 'thinking' ? '14 8' : 'none'}
        />
        <ellipse
          cx="100"
          cy="100"
          rx="76"
          ry="28"
          transform="rotate(34 100 100)"
          fill="none"
          stroke={pal.ring}
          strokeWidth="0.9"
          opacity="0.55"
        />
      </svg>

      {/* Core sphere */}
      <div
        className={`relative rounded-full transition-transform duration-150 ${
          state === 'stopped' ? '' : 'nexus-orb-fallback'
        }`}
        style={{
          width: innerSize,
          height: innerSize,
          background: pal.core,
          boxShadow: `0 0 ${Math.round(size * 0.24)}px ${pal.glow}, inset 0 1px 14px rgba(255,255,255,0.22)`,
          transform: `scale(${scale.toFixed(3)})`,
        }}
      />
    </div>
  );
};
