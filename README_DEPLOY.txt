DEPLOY ON HEROKU

Put app.py, Procfile, requirements.txt, index.html and .python-version
in the top folder (not inside another folder).

heroku login
git init
git add app.py Procfile requirements.txt index.html .python-version
git commit -m "site"
heroku create
heroku addons:create heroku-postgresql:essential-0     (paid)
heroku config:set API_KEY=yourkey ADMIN_PASSWORD=longrandompassword TRUST_PROXY=1
heroku pg:wait
git push heroku HEAD:main
heroku ps:scale web=1
heroku open

Error check: heroku logs --tail
