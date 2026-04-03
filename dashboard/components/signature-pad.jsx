"use client";

import { useEffect, useRef, useState } from "react";

import { ActionButton } from "@/components/ui";

export default function SignaturePad({ onChange }) {
  const canvasRef = useRef(null);
  const drawingRef = useRef(false);
  const inkRef = useRef(false);
  const [hasInk, setHasInk] = useState(false);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const resize = () => {
      const ratio = typeof window !== "undefined" ? window.devicePixelRatio || 1 : 1;
      const rect = canvas.getBoundingClientRect();
      canvas.width = Math.floor(rect.width * ratio);
      canvas.height = Math.floor(rect.height * ratio);
      const context = canvas.getContext("2d");
      context.scale(ratio, ratio);
      context.lineCap = "round";
      context.lineJoin = "round";
      context.lineWidth = 2.5;
      context.strokeStyle = "#1c273f";
      context.fillStyle = "#fffdf8";
      context.fillRect(0, 0, rect.width, rect.height);
      inkRef.current = false;
      setHasInk(false);
      onChange("", false);
    };
    resize();
    window.addEventListener("resize", resize);
    return () => window.removeEventListener("resize", resize);
  }, [onChange]);

  function pointFromEvent(event) {
    const canvas = canvasRef.current;
    const rect = canvas.getBoundingClientRect();
    const source = "touches" in event ? event.touches[0] : event;
    return {
      x: source.clientX - rect.left,
      y: source.clientY - rect.top
    };
  }

  function begin(event) {
    event.preventDefault();
    const canvas = canvasRef.current;
    const context = canvas.getContext("2d");
    const point = pointFromEvent(event);
    drawingRef.current = true;
    context.beginPath();
    context.moveTo(point.x, point.y);
  }

  function move(event) {
    if (!drawingRef.current) return;
    event.preventDefault();
    const canvas = canvasRef.current;
    const context = canvas.getContext("2d");
    const point = pointFromEvent(event);
    context.lineTo(point.x, point.y);
    context.stroke();
    if (!hasInk) {
      setHasInk(true);
    }
    inkRef.current = true;
  }

  function end() {
    if (!drawingRef.current) return;
    drawingRef.current = false;
    const canvas = canvasRef.current;
    const dataUrl = inkRef.current ? canvas.toDataURL("image/png") : "";
    onChange(dataUrl, !!dataUrl);
  }

  function clearPad() {
    const canvas = canvasRef.current;
    const context = canvas.getContext("2d");
    const rect = canvas.getBoundingClientRect();
    context.clearRect(0, 0, rect.width, rect.height);
    context.fillStyle = "#fffdf8";
    context.fillRect(0, 0, rect.width, rect.height);
    inkRef.current = false;
    setHasInk(false);
    onChange("", false);
  }

  return (
    <div className="space-y-3">
      <canvas
        ref={canvasRef}
        className="h-48 w-full rounded-[24px] border border-ink/12 bg-[#fffdf8] touch-none"
        onMouseDown={begin}
        onMouseMove={move}
        onMouseUp={end}
        onMouseLeave={end}
        onTouchStart={begin}
        onTouchMove={move}
        onTouchEnd={end}
      />
      <div className="flex justify-end">
        <ActionButton type="button" tone="secondary" onClick={clearPad}>
          Clear signature
        </ActionButton>
      </div>
    </div>
  );
}
