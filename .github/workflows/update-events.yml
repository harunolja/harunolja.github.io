name: Update and publish Harunolja
on:
  schedule:
    - cron: '0 21 * * *'
  workflow_dispatch:
permissions:
  contents: read
concurrency:
  group: harunolja-event-update
  cancel-in-progress: false
jobs:
  update:
    runs-on: ubuntu-latest
    timeout-minutes: 45
    permissions:
      contents: write
    steps:
      - uses: actions/checkout@v4
        with:
          ref: main
      - uses: actions/setup-python@v5
        with:
          python-version: '3.12'
      - name: Collect events, places and visitor statistics
        env:
          BUSAN_API_KEY: ${{ secrets.BUSAN_API_KEY }}
          NATIONAL_FESTIVAL_API_KEY: ${{ secrets.NATIONAL_FESTIVAL_API_KEY }}
          TOUR_API_KEY: ${{ secrets.TOUR_API_KEY }}
          VISITOR_API_KEY: ${{ secrets.VISITOR_API_KEY }}
        run: python scripts/update_events.py
      - name: Save public data to repository
        run: |
          git config user.name "harunolja-bot"
          git config user.email "bot@users.noreply.github.com"
          git add data/events.json data/places.json data/visitors.json
          if ! git diff --cached --quiet; then
            git commit -m "Update Harunolja public data"
            git push origin main
          fi
      - name: Prepare only public website files
        run: |
          mkdir -p public/data
          cp index.html public/
          cp data/events.json data/places.json data/visitors.json public/data/
      - uses: actions/upload-pages-artifact@v3
        with:
          path: public
  deploy:
    needs: update
    runs-on: ubuntu-latest
    permissions:
      pages: write
      id-token: write
    environment:
      name: github-pages
      url: ${{ steps.deployment.outputs.page_url }}
    steps:
      - name: Deploy Harunolja
        id: deployment
        uses: actions/deploy-pages@v4
