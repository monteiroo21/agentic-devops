Examples from another site, a library whose personas are a student who wants to book a study room and a reader who
wants to borrow a book, each with the problem as the link checker found it and its rating:

- problem {"id": "problem-1", "rule": "unreachable", "url": "https://www.riversidelibrary.example/rooms/book", "error": "timeout", "tag": "a", "text": "Book a study room", "where": "page content", "heading": "Study rooms", "context": "Quiet rooms for up to six people. Book a study room"}
  rating {"id": "problem-1", "reason": "The student can't book a study room, which is what they came for, as the booking page never answers.", "impact": "critical"}
- problem {"id": "problem-2", "rule": "broken-link", "url": "https://www.riversidelibrary.example/events/poetry-night", "status": 404, "tag": "a", "text": "Poetry night", "where": "page content", "heading": "What's on"}
  rating {"id": "problem-2", "reason": "One event's page is gone, which neither persona needs: the student and the reader can still do what they came for.", "impact": "minor"}
- problem {"id": "problem-3", "rule": "broken-link", "url": "https://www.riversidelibrary.example/catalogue/the-silent-river", "status": 500, "tag": "a", "text": "The Silent River by Ana Costa", "where": "page content", "heading": "New books"}
  rating {"id": "problem-3", "reason": "The reader can't open this one book's page, but can still find and borrow the others.", "impact": "serious"}
- problem {"id": "problem-4", "rule": "broken-resource", "url": "https://www.riversidelibrary.example/img/reading-room.jpg", "status": 404, "tag": "img", "alt": "The reading room on the first floor"}
  rating {"id": "problem-4", "reason": "Visitors miss the photo of the reading room, but nothing they came for depends on it.", "impact": "moderate"}
- problem {"id": "problem-5", "rule": "broken-resource", "url": "https://www.riversidelibrary.example/css/print.css", "status": 404, "tag": "link", "rel": "stylesheet", "media": "print"}
  rating {"id": "problem-5", "reason": "It is only used for printing, so on screen nothing changes for any persona.", "impact": "minor"}
- problem {"id": "problem-6", "rule": "broken-link", "url": "https://www.riversidelibrary.example/support-us/donate", "status": 500, "tag": "a", "text": "Donate", "where": "header, menu or footer", "heading": "Riverside Library"}
  rating {"id": "problem-6", "reason": "Neither persona comes to donate: the footer link fails only visitors who want to give.", "impact": "minor"}
