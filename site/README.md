# iCompass browser demo

The static files in dist/ demonstrate the product workflow without a Python server,
account, uploaded resume, API key or live model. All universities, requirements and
applicant details are fictional. Research and writing load labelled preset examples.
Edits are saved only in localStorage; reset returns to the fictional fixtures.

Serve locally: `python -m http.server 4173 --directory site/dist --bind 127.0.0.1`.
Open http://127.0.0.1:4173. No build or installation is required.

The complete local application remains in ../frontend and ../backend. This demo
does not replace it. Branding, illustration and font assets reuse the public
iCompass frontend and retain the licenses in ../licenses.
