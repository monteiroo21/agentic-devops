---
name: impact
description: How much each problem the link checker found on a page hurts the site's personas.
category: links
wcag: null
tools: [rate_impact]
---

### What each problem shows

- rule: broken-link, a link whose page answers with an error; unreachable, a link whose server didn't answer; or
  broken-resource, an image, stylesheet or script the page loads that answers with an error;
- url, and status or error: what the link checker got;
- for a link: its text; where it is, in the page's own content or in the site's header, menu or footer, which every
  page shares; the heading of the part of the page it is in; and the text around it (context);
- for a resource: its tag, img, link or script; for a stylesheet, its rel and media, where media print means it is
  only used when the page is printed; for an image, its alt.

### How to judge

Ask what a persona would have used the link or resource for, and whether its failing stops them from doing what they
came for. Judge by what the problem shows: its text, where it is, its heading, the text around it, and its url. A
link a persona needs for their task matters more than one they would pass by. Don't give a problem a purpose it
doesn't show: if nothing it shows ties it to what a persona came for, it doesn't stop them.

### Impact

- critical: it stops a persona from doing what they came for, like the booking, buying, help or contact link on the
  way to their task, when it doesn't work;
- serious: a persona loses something they would want, but can still do what they came for, like one product, event or
  tour page they can't open while the others work, or a document they can't get;
- moderate: they can get there another way, or the page looks or works worse, like a missing image in the page's
  content, or a link to a page the menu also leads to;
- minor: they would hardly notice, like a link to an old post or to a page none of the personas needs, or a
  stylesheet only used for printing.

In the reason, say who it hurts and how, in one sentence, or that it doesn't stop any of them.
