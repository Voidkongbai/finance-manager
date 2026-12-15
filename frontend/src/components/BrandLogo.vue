<script setup lang="ts">
import { useId } from 'vue'

const uid = useId()
const bgId = `zb-bg-${uid}`
const glowId = `zb-glow-${uid}`
const borderId = `zb-border-${uid}`
const rightPageId = `zb-page-r-${uid}`
const spineId = `zb-spine-${uid}`
const ribbonId = `zb-ribbon-${uid}`
</script>

<template>
  <svg class="brand-logo-svg" viewBox="0 0 64 64" fill="none" aria-hidden="true">
    <defs>
      <linearGradient :id="bgId" x1="8" y1="2" x2="56" y2="62" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="#3B82F6" />
        <stop offset="55%" stop-color="#2563EB" />
        <stop offset="100%" stop-color="#1E40AF" />
      </linearGradient>
      <radialGradient :id="glowId" cx="16" cy="10" r="42" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="#93C5FD" stop-opacity="0.4" />
        <stop offset="100%" stop-color="#2563EB" stop-opacity="0" />
      </radialGradient>
      <linearGradient :id="borderId" x1="32" y1="2" x2="32" y2="62" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.34" />
        <stop offset="100%" stop-color="#FFFFFF" stop-opacity="0.06" />
      </linearGradient>
      <linearGradient
        :id="rightPageId"
        x1="32"
        y1="20"
        x2="52"
        y2="48"
        gradientUnits="userSpaceOnUse"
      >
        <stop offset="0%" stop-color="#EFF6FF" />
        <stop offset="100%" stop-color="#DBEAFE" />
      </linearGradient>
      <linearGradient :id="spineId" x1="32" y1="34" x2="36" y2="34" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="#1E3A8A" stop-opacity="0.2" />
        <stop offset="100%" stop-color="#1E3A8A" stop-opacity="0" />
      </linearGradient>
      <linearGradient :id="ribbonId" x1="42" y1="13" x2="42" y2="30" gradientUnits="userSpaceOnUse">
        <stop offset="0%" stop-color="#34D399" />
        <stop offset="100%" stop-color="#059669" />
      </linearGradient>
    </defs>

    <rect x="2" y="2" width="60" height="60" rx="15" :fill="`url(#${bgId})`" />
    <rect x="2" y="2" width="60" height="60" rx="15" :fill="`url(#${glowId})`" />
    <rect
      x="2.5"
      y="2.5"
      width="59"
      height="59"
      rx="14.5"
      :stroke="`url(#${borderId})`"
      stroke-width="1"
    />

    <path
      d="M15 47.2 C15 45.8 16.2 44.8 17.8 44.8 H27 C29.2 44.8 31 45.7 32 47 C33 45.7 34.8 44.8 37 44.8 H46.2 C47.8 44.8 49 45.8 49 47.2 V48.2 C49 49.8 47.7 51 46 51 H36.8 C34.8 51 33.2 51.6 32 52.6 C30.8 51.6 29.2 51 27.2 51 H18 C16.3 51 15 49.8 15 48.2 Z"
      fill="#0F172A"
      fill-opacity="0.24"
    />
    <path
      d="M13 20.5 C13 18.5 14.6 17 16.6 17 H27 C29.8 17 32 19 32 21.6 V49 C30.5 47.6 28.6 46.9 26.4 46.9 H16.6 C14.6 46.9 13 45.3 13 43.3 Z"
      fill="#FFFFFF"
    />
    <path
      d="M51 20.5 C51 18.5 49.4 17 47.4 17 H37 C34.2 17 32 19 32 21.6 V49 C33.5 47.6 35.4 46.9 37.6 46.9 H47.4 C49.4 46.9 51 45.3 51 43.3 Z"
      :fill="`url(#${rightPageId})`"
    />
    <path
      d="M32 21.6 C32 20.2 33 19.2 34.2 18.4 L36 17.6 V47.3 C34.4 47.6 33.1 48.1 32 49 Z"
      :fill="`url(#${spineId})`"
    />

    <line
      x1="17.8"
      y1="24.8"
      x2="27.2"
      y2="24.8"
      stroke="#2563EB"
      stroke-opacity="0.86"
      stroke-width="2.4"
      stroke-linecap="round"
    />
    <line
      x1="17.8"
      y1="30.6"
      x2="24.6"
      y2="30.6"
      stroke="#93C5FD"
      stroke-width="2.4"
      stroke-linecap="round"
    />
    <path
      d="M21.4 35.4 C21.8 37.9 22.8 38.9 25.3 39.3 C22.8 39.7 21.8 40.7 21.4 43.2 C21 40.7 20 39.7 17.5 39.3 C20 38.9 21 37.9 21.4 35.4 Z"
      fill="#2563EB"
    />
    <path
      d="M38.8 14.6 C38.8 13.7 39.5 13 40.4 13 H44.4 C45.3 13 46 13.7 46 14.6 V29.6 L42.4 26.8 L38.8 29.6 Z"
      :fill="`url(#${ribbonId})`"
    />
    <line
      x1="36.8"
      y1="35.6"
      x2="46.4"
      y2="35.6"
      stroke="#2563EB"
      stroke-opacity="0.34"
      stroke-width="2.4"
      stroke-linecap="round"
    />
    <line
      x1="36.8"
      y1="41"
      x2="43.6"
      y2="41"
      stroke="#10B981"
      stroke-width="2.4"
      stroke-linecap="round"
    />
  </svg>
</template>
