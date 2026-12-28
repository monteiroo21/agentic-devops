Examples from other sites, each with the link from list_links and its destination from get_destination_summary:

- link {"text": "Poetry night", "url": "https://www.riversidelibrary.example/events/poetry-night"}
  destination {"status": 200, "title": "Riverside Library", "heading": "Oops!", "words": "Oops! The page you were looking for has moved or never existed. Try the search box above.", "word_count": 16}
  fail: the page says what was asked for isn't there.
- link {"text": "The Silk Road", "url": "https://www.citymuseum.example/exhibitions/silk-road"}
  destination {"status": 200, "title": "The Silk Road | City Museum", "heading": "This exhibition has ended", "words": "This exhibition has ended and its page is no longer available. See what's on now.", "word_count": 15}
  fail: the page says the exhibition the link names is gone.
- link {"text": "Lost property", "url": "https://www.riversidelibrary.example/lost-property"}
  destination {"status": 200, "title": "Lost property | Riverside Library", "heading": "Lost something?", "words": "If you left something behind, ask at the front desk. We keep lost items for 30 days.", "word_count": 64}
  pass: it is a real page whose topic is lost things.
- link {"text": "Membership", "url": "https://www.riversidelibrary.example/join"}
  destination {"status": 200, "title": "Join the library | Riverside Library", "heading": "Become a member", "words": "Membership is free for residents. Fill in the form to join.", "word_count": 11}
  pass: there are few words, but it is the membership page, named in other words.
- link {"text": "Tote bag €12", "url": "https://shop.citymuseum.example/tote-bag"}
  destination {"status": 200, "title": "Tote bag | City Museum shop", "heading": "Tote bag", "words": "Tote bag €12. Out of stock. Tell me when it's back", "word_count": 48}
  pass: the product is out of stock, but its page is still there.
- link {"text": "Opening hours", "url": "http://www.riversidelibrary.example/hours", "redirects": 1, "final_url": "https://www.riversidelibrary.example/visit/opening-hours"}
  destination {"status": 200, "title": "Opening hours | Riverside Library", "heading": "Opening hours"}
  pass: the page moved, but the link still ends on the opening hours.
- link {"text": "Summer reading challenge", "url": "https://www.riversidelibrary.example/events/summer-reading-2025", "redirects": 1, "final_url": "https://www.riversidelibrary.example/"}
  destination {"status": 200, "title": "Riverside Library", "heading": "Welcome to Riverside Library"}
  fail: the link names one event but ends on the homepage.
- link {"text": "Bookbinding for beginners", "url": "https://www.riversidelibrary.example/events/bookbinding", "redirects": 1, "final_url": "https://www.riversidelibrary.example/events/"}
  destination {"status": 200, "title": "Events | Riverside Library", "heading": "What's on"}
  fail: the link names one workshop but ends on the list of all events, so the workshop's page is probably gone.
- link {"text": "My loans", "url": "https://www.riversidelibrary.example/account/loans", "redirects": 1, "final_url": "https://www.riversidelibrary.example/signin?next=/account/loans"}
  destination {"status": 200, "title": "Sign in | Riverside Library", "heading": "Sign in"}
  pass: a reader's loans are private, so asking them to sign in first is expected.
- link {"text": "Annual report 2025 (PDF)", "url": "https://www.riversidelibrary.example/files/annual-report-2025.pdf", "redirects": 1, "final_url": "https://www.riversidelibrary.example/signin?next=/files/annual-report-2025.pdf"}
  destination {"status": 200, "title": "Sign in | Riverside Library", "heading": "Sign in"}
  fail: an annual report is a public document, but the link ends on a sign-in page.
- link {"text": "The Silent River by Ana Costa €18", "url": "https://www.riversidelibrary.example/shop/the-silent-river"}
  destination {"status": 200, "title": "Winter Light by Rui Mendes | Riverside Library shop", "heading": "Winter Light"}
  fail: the link names one book, but the page is about another.
- link {"text": "Holiday opening hours", "url": "https://www.riversidelibrary.example/visit/holidays"}
  destination {"status": 200, "title": "Fines and fees | Riverside Library", "heading": "Fines and fees"}
  fail: the link promises opening hours, but the page is about fines.
- link {"text": "Read more", "url": "https://www.riversidelibrary.example/news/new-wing"}
  destination {"status": 200, "title": "The new wing opens in May | Riverside Library", "heading": "The new wing opens in May"}
  pass: "Read more" names no destination, so it can't disagree with the page, which is a real news story.
- link {"text": "What's on", "url": "https://www.riversidelibrary.example/whats-on"}
  destination {"status": 200, "title": "Riverside Library"}
  pass: the URL agrees with the text, and a title that is only the site's name doesn't say otherwise.
