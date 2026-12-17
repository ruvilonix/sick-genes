# sickgenes

The source code for [sickgenes.xyz](https://sickgenes.xyz), a site that collects gene findings from ME/CFS studies. Visitors can look up a gene and see which studies have reported it.

The code is not tied to ME/CFS. The site name, home page text, about page and literature search terms are all set in the admin, so it can be used for any disease.

It is a Django app. It runs on SQLite, which needs no setup, or on PostgreSQL.

## Quick start

You need Python 3.13 or newer.

Clone the repository and install the dependencies:

```
git clone https://github.com/ruvilonix/sick-genes.git
cd sick-genes
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-base.txt
```

Create a file called `.env` in the project root:

```
SECRET_KEY="change-me"
DEBUG="True"
ALLOWED_HOSTS="localhost 127.0.0.1 [::1]"
CONTACT_EMAIL_ADDRESS="you@example.com"
```

You can generate a secret key with:

```
python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
```

The data is kept in `db.sqlite3` in the project folder.

Set up the database, import the gene list from HGNC (this downloads about 35 MB and can take a few minutes), and create an admin account:

```
python manage.py migrate
python manage.py import_molecule_data hgnc
python manage.py createsuperuser
```

Start the site:

```
python manage.py runserver
```

It is now running at http://127.0.0.1:8000.

## Using PostgreSQL

For a public site, PostgreSQL is the better choice. Install the full requirements, which add the PostgreSQL driver, and add the database to `.env`:

```
pip install -r requirements.txt
```

```
DATABASE_URL="postgres://USER:PASSWORD@localhost:5432/DATABASE"
```

`psycopg2` builds from source and needs the PostgreSQL client headers (`libpq-dev` on Debian/Ubuntu, `libpq-devel` on Fedora). If you would rather not install them, use `pip install psycopg2-binary` instead for local development.

One difference on SQLite: gene search ignores case only for the letters A to Z. A few HGNC aliases contain lowercase Greek letters, such as `FRγ` (an alias of FOLR3). Searching `frγ` finds it, but `FRΓ`, with a capital gamma, does not. PostgreSQL finds both.

## Adding data

Log in at http://127.0.0.1:8000/admin with the account you created.

1. Under **Site Configurations**, set the site name, home page and about text, and the literature search terms used on gene pages.
2. Under **Diseases**, add the phenotypes you want to tag study cohorts with.
3. Use **Add Study** in the site's menu to add a study. New studies are hidden from the public until you publish them.
4. On the study page, add a cohort, then paste in its genes.

Hidden studies are listed under **Hidden Studies** in the menu.

### The gene network

The **Network** page draws the genes with findings, joined by their [STRING](https://string-db.org/) protein interactions. It needs the interactions imported first:

```
python manage.py import_molecule_data string
```

This asks STRING's API about the genes that have findings (a few requests, about ten seconds), and replaces the stored interactions. Run it again after adding studies, so new genes get their interactions. Genes STRING has no protein for, mostly microRNAs and other non-coding genes, are listed at the end and left out of the network.

## Running the tests

```
python manage.py test sickgenes
```

The tests use whichever database is configured. With PostgreSQL, the database user must be allowed to create databases.

Pull requests run the tests on both SQLite and PostgreSQL, and also run the linter [ruff](https://docs.astral.sh/ruff/) (configured in `pyproject.toml`) and check that every model change has a migration:

```
pip install -r requirements-dev.txt
ruff check .
python manage.py makemigrations --check
```

## Deployment

The `Procfile` runs the site with gunicorn and applies migrations and collects static files on each release. It works as-is on Dokku or Heroku-style hosts, which install `requirements.txt` and provide `DATABASE_URL`. In production, set `DEBUG="False"` and set `ALLOWED_HOSTS` to your domain.

## Data sources

Gene names and symbols come from the [HGNC](https://www.genenames.org/) database. Protein interactions come from [STRING](https://string-db.org/) (CC BY 4.0).

The network page uses [sigma.js](https://www.sigmajs.org/) and [graphology](https://graphology.github.io/), vendored in `sickgenes/static/sickgenes/vendor/` with their MIT licences.
