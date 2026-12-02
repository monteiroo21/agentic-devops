---
name: destination
description: Whether following each link gives a user what its text promises, and not an error page, a page that
  says it is gone, the homepage, a list or a sign-in page instead, or another page.
category: links
wcag: null
tools: [list_links, get_destination_summary]
---

### When to look closer

list_links gives each link's text and URL and, if it was redirected, the URL it ended on (final_url). Only the page
it leads to shows whether it gives what the link promises, so read the destination of every link with
get_destination_summary. You can only pass or fail a link whose destination you read; if you didn't read it, the
answer is unsure.

### How to judge

Does following the link give the user what its text promises?
A link promises what its text names. A link around a card can hold a name, a price and more, so compare the name.
Compare it with the URL the link ended on and the title, heading and first words of the page there. A status of 200
only means the server answered: an error page or an empty page can return it too.

It fails when the page it ends on:
- is an error page: it says it can't find what was asked for, like "page not found" or "we couldn't find that", or
  shows an error instead of content, like "something went wrong";
- says that what the link names is gone, like "no longer available" or "has been removed";
- has nothing of its own: an empty page, a placeholder that only sends you somewhere else, or a domain parked for
  sale. A very low word_count can show this, but a short page doesn't fail for that alone;
- is the homepage, instead of the specific page the link names;
- is a general list, like all the tours or all the products, instead of the one item the link names, which usually
  means that item was removed;
- is a sign-in page, when the link leads to something that should be public, like an article, a product or a
  document to download;
- names something else than the link: a different product, place, event or person, a different topic, like the
  returns policy for a link to delivery times, or a different date, year or edition.

It passes when the page gives what the link promises:
- even at a new address: the same page over https, with or without a slash at the end, in a new place on the site
  or on a new domain;
- even in other words, like "Contact" and "Get in touch", or when the page says more than the link, like
  "Exhibitions" and "Current and upcoming exhibitions";
- even behind a sign-in page, when the link leads to something only a signed-in user can see, like an account, an
  order history or a basket;
- even with little on it, when it is real content, like a contact page with a form, or a product that is out of
  stock but still has its own page with its details. A page whose topic is something missing, like an article about
  lost luggage, is real content too.
Text that names no destination, like "read more" or "click here", can't disagree with a page: such a link fails only
for an error page, a page that says it is gone or a page with nothing of its own. A title or heading that is only
the site's name doesn't show what the page is about, so judge by the URL then, and if that doesn't settle it either,
it can't be decided.

### Impact

- critical: it stops visitors from reaching something they came for, like a booking, shop or contact link that ends
  on an error page, on the homepage or on another page;
- serious: what they would want is gone, locked away or swapped, like a product whose page says it is no longer
  there, a public document behind a sign-in page, or a link that names one product and leads to another;
- moderate: they can find what they want another way, like a section link that ends on the homepage, whose menu
  leads there, or a footer link that leads to a related help page instead of the one it names;
- minor: they would hardly notice, like an old page few people look for, or last year's edition of one.
Fixes look like "link to the product's new page", "remove the link", "make the document public", "answer the page
with status 404 or 410" or "change the link's text to name the page it leads to".
