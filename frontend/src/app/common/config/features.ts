/**
 * Copyright 2026 Google LLC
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

/**
 * Switches for hiding whole features from users.
 *
 * Set a flag to `false` to remove that feature's menu entries and shortcuts
 * and redirect its page to the home page. Set it back to `true` to restore it.
 */
export const FEATURES = {
  /** Virtual Try-On page, its "Try-On" shortcut and the workflow Image mode. */
  virtualTryOn: false,
  /** Templates page (sidebar button; templates are managed under Admin). */
  funTemplates: true,
  /** Workflows: list, editor and execution history. */
  workflows: false,
  /** Image page: the Watermark selector. Off means no watermark is added. */
  watermarkOption: false,
  /** Image page: the Google Search grounding toggle. Off means not used. */
  googleSearch: false,
  /** Image and video pages: the Enhance Prompt toggle. Off means not used. */
  enhancePrompt: false,
};
