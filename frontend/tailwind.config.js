/**
 * Copyright 2025 Google LLC
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

/** @type {import('tailwindcss').Config} */
// KSIA brand palette. Sunrise Orange is a highlight colour: use it sparingly.
const ksia = {
  dark: '#323237', // Dark Riyadh Sandstone
  warm: '#9b6e4b', // Warm Riyadh Sandstone
  sunlit: '#e6dcc8', // Sunlit Riyadh Sandstone
  orange: '#ff7300', // Sunrise Orange
};

// Accent scale built around Sunrise Orange (500).
const sunriseOrange = {
  50: '#fff4eb',
  100: '#ffe4cc',
  200: '#ffc999',
  300: '#ffab66',
  400: '#ff8f33',
  500: ksia.orange,
  600: '#e06500',
  700: '#b85300',
  800: '#8f4100',
  900: '#6b3100',
  950: '#3d1c00',
};

// Secondary accent scale built around Warm Riyadh Sandstone (500).
const warmSandstone = {
  50: '#faf6f1',
  100: '#f2e8dc',
  200: '#e6d4bf',
  300: '#d2b799',
  400: '#b89273',
  500: ksia.warm,
  600: '#85593a',
  700: '#6b4730',
  800: '#523727',
  900: '#3d2a1f',
  950: '#241812',
};

// Warm neutrals running from Sunlit (200) to Dark Riyadh Sandstone (800).
const sandstoneNeutral = {
  50: '#faf8f4',
  100: '#f3eee5',
  200: ksia.sunlit,
  300: '#cdc4b4',
  400: '#a8a196',
  500: '#837e77',
  600: '#625f5c',
  700: '#48474a',
  800: ksia.dark,
  900: '#26262a',
  950: '#1a1a1d',
};

module.exports = {
  content: ['./src/**/*.{html,ts}'],
  theme: {
    extend: {
      colors: {
        ksia,
        // Blue family -> Sunrise Orange accents.
        blue: sunriseOrange,
        sky: sunriseOrange,
        // Violet family -> Warm Riyadh Sandstone accents.
        indigo: warmSandstone,
        violet: warmSandstone,
        purple: warmSandstone,
        fuchsia: warmSandstone,
        pink: warmSandstone,
        // Greys -> warm sandstone neutrals.
        neutral: sandstoneNeutral,
        gray: sandstoneNeutral,
        zinc: sandstoneNeutral,
        stone: sandstoneNeutral,
        slate: sandstoneNeutral,
        // red, orange, amber, yellow, green, emerald, teal and rose keep their
        // defaults because they signal errors, warnings and success.
      },
    },
  },
  plugins: [],
};
