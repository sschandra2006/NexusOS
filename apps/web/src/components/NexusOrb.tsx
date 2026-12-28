import React, { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';

export type OrbState = 'standby' | 'listening' | 'thinking' | 'acting' | 'stopped';

interface Props {
  state: OrbState;
  size?: number;
  amplitude?: number;
}

const STATE_COLORS: Record<OrbState, [number, number, number]> = {
  standby: [0.68, 0.14, 0.16],   // calm deep crimson
  listening: [0.94, 0.27, 0.27], // crisp active red
  thinking: [0.85, 0.38, 0.22],  // muted ember
  acting: [0.86, 0.15, 0.15],    // sharp scarlet
  stopped: [0.42, 0.42, 0.46],   // neutral ash stop
};

const VERT = `
  uniform float uTime;
  uniform float uAmp;
  varying vec3 vNormal;
  varying vec3 vPos;
  void main() {
    float wave = sin(position.x * 3.8 + uTime * 2.1) * cos(position.y * 3.8 - uTime * 1.7) * (0.045 + uAmp * 0.16);
    vec3 displaced = position + normal * wave;
    vNormal = normalize(normalMatrix * normal);
    vPos = displaced;
    gl_Position = projectionMatrix * modelViewMatrix * vec4(displaced, 1.0);
  }
`;

const FRAG = `
  uniform vec3 uColor;
  uniform float uTime;
  varying vec3 vNormal;
  varying vec3 vPos;
  void main() {
    float fresnel = pow(1.0 - max(dot(vNormal, vec3(0.0, 0.0, 1.0)), 0.0), 2.4);
    float sheen = 0.5 + 0.5 * sin(vPos.y * 4.5 + uTime * 1.8);
    vec3 core = mix(vec3(0.03, 0.03, 0.04), uColor, 0.42 + sheen * 0.28);
    vec3 col = mix(core, vec3(0.98, 0.88, 0.88), fresnel * 0.62);
    float alpha = 0.72 + fresnel * 0.28;
    gl_FragColor = vec4(col, alpha);
  }
`;

export const NexusOrb: React.FC<Props> = ({ state, size = 180, amplitude = 0 }) => {
  const hostRef = useRef<HTMLDivElement>(null);
  const stateRef = useRef<OrbState>(state);
  const ampRef = useRef<number>(amplitude);
  const [webglFailed, setWebglFailed] = useState(false);

  stateRef.current = state;
  ampRef.current = amplitude;

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;

    let renderer: THREE.WebGLRenderer;
    try {
      renderer = new THREE.WebGLRenderer({ alpha: true, antialias: true });
    } catch {
      setWebglFailed(true);
      return;
    }

    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
    renderer.setSize(size, size);
    host.innerHTML = '';
    host.appendChild(renderer.domElement);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(42, 1, 0.1, 20);
    camera.position.z = 3.2;

    const targetColor = new THREE.Color(...STATE_COLORS[stateRef.current]);
    const uniforms = {
      uTime: { value: 0 },
      uAmp: { value: 0 },
      uColor: { value: targetColor.clone() },
    };

    const geo = new THREE.IcosahedronGeometry(0.92, 3);
    const mat = new THREE.ShaderMaterial({
      vertexShader: VERT,
      fragmentShader: FRAG,
      uniforms,
      transparent: true,
    });
    const orb = new THREE.Mesh(geo, mat);
    scene.add(orb);

    const ringGeo = new THREE.RingGeometry(1.12, 1.135, 96);
    const ringMat = new THREE.MeshBasicMaterial({
      color: 0xffffff,
      transparent: true,
      opacity: 0.16,
      side: THREE.DoubleSide,
    });
    const ring = new THREE.Mesh(ringGeo, ringMat);
    ring.rotation.x = 0.65;
    scene.add(ring);

    let raf = 0;
    let last = performance.now();
    const tick = (now: number) => {
      raf = requestAnimationFrame(tick);
      if (document.hidden) {
        last = now;
        return;
      }
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;

      const cur = stateRef.current;
      const speed = cur === 'listening' ? 2.1 : cur === 'thinking' ? 1.5 : cur === 'acting' ? 2.6 : 0.75;
      uniforms.uTime.value += dt * speed;
      const ampTarget = cur === 'listening' ? Math.max(0.28, ampRef.current) : cur === 'acting' ? 0.22 : cur === 'thinking' ? 0.14 : 0.04;
      uniforms.uAmp.value += (ampTarget - uniforms.uAmp.value) * 0.12;
      uniforms.uColor.value.lerp(new THREE.Color(...STATE_COLORS[cur]), 0.08);

      orb.rotation.y += dt * (cur === 'thinking' ? 0.9 : 0.25);
      ring.rotation.z -= dt * 0.22;
      renderer.render(scene, camera);
    };
    raf = requestAnimationFrame(tick);

    return () => {
      cancelAnimationFrame(raf);
      geo.dispose();
      mat.dispose();
      ringGeo.dispose();
      ringMat.dispose();
      renderer.dispose();
    };
  }, [size]);

  if (webglFailed) {
    const rgb = STATE_COLORS[state].map((c) => Math.round(c * 255)).join(',');
    return (
      <div
        className="nexus-orb-fallback rounded-full"
        style={{
          width: size,
          height: size,
          background: `radial-gradient(circle at 35% 30%, rgba(255,255,255,0.6), rgba(${rgb},0.55) 45%, rgba(11,13,16,0.95) 85%)`,
          border: '1px solid rgba(255,255,255,0.18)',
        }}
      />
    );
  }

  return <div ref={hostRef} style={{ width: size, height: size }} className="flex items-center justify-center shrink-0" />;
};
