# 0002: preview of HTML a model wrote, in an isolated frame

Status: accepted
Date: 2026-12-31

## Context

People ask the workplace for web pages and want to see them beside the conversation
(Fidonis/papaia#905). The concept excludes HTML and script written by a model (non-goal N4), and
decision D7 builds layouts only from a closed block catalogue: the workplace's own page must
never run or lay out a model's markup.

A page a model wrote can carry content of the conversation, of files and of tool results, and a
document with planted instructions can steer what goes into it. The display therefore has to
keep two things from happening: the markup acting inside the workplace, and anything leaving the
browser.

## Decision

Model-written HTML is shown only in a frame that is isolated from the workplace and from the
network. It runs no script.

- **A document of its own.** work-bff serves it (`GET /api/v1/preview/frame`) with its own
  `Content-Security-Policy`. A `srcdoc`, `blob:` or `data:` frame is not used: it inherits the
  policy of the workplace, which refuses a page's inline styles, and loosening that policy would
  loosen the workplace.
- **No origin.** The frame carries `sandbox="allow-scripts"` and the policy says the same:
  without `allow-same-origin` it reaches neither the workplace's page, cookies nor storage, and
  without `allow-popups`, `allow-forms` or `allow-top-navigation` it opens, sends and leaves
  nothing.
- **No request.** `default-src 'none'`; inline styles and `data:` pictures, media and fonts.
- **No script of the page.** The policy names the one script of the frame's document by its
  hash. That script takes the page from the workplace as a message, parses it into an inert
  document and moves the nodes over.
- **What no policy governs is removed** by that script before the page is shown: every `link`
  (`preconnect` and `dns-prefetch` resolve names, which can carry data), `meta http-equiv`
  (a refresh navigates), `base`, frames and objects, event attributes, and the addresses of links
  (also of MathML elements) other than places on the page itself. The workplace's own policy (`default-src 'self'` as
  `frame-src`) refuses to navigate the frame elsewhere in any case.

The source is copied or saved as the model wrote it. The preview says so: a saved file opened by
the person is not isolated.

## Alternatives

- **Running the page's scripts in the same frame.** A policy does not stop a script from
  opening WebRTC connections or adding a connection hint, so "no request from the frame" would
  not hold in the browsers in use. Interactive pages therefore do not work in the preview. This
  can be decided anew when browsers enforce it (for instance the CSP directive `webrtc`).
- **Removing scripts from the text on the server.** A second HTML parser that reads the markup
  differently from the browser's is a known source of bypasses.

## Consequences

- N4 and D7 stand for the workplace's own pages and for generated views. The preview shows the
  markup of an answer and changes nothing of either.
- Pages that need scripts, libraries, web fonts or pictures from elsewhere look or behave
  differently than outside. The model is told so with each request of a conversation.
- The check in a browser: a page with every kind of request against a listener on another port
  opens not one connection from the frame, while the same page without the frame opens them.
