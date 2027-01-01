from scrapers.freelancer import FreelancerScraper
from scrapers.workana import WorkanaScraper
from scrapers.dice import DiceScraper
from scrapers.peopleperhour import PeoplePerHourScraper
from scrapers.crowdworks import CrowdWorksScraper
from scrapers.freelancermap import FreelancermapScraper

SCRAPERS = {
    FreelancerScraper.name: FreelancerScraper,
    WorkanaScraper.name: WorkanaScraper,
    DiceScraper.name: DiceScraper,
    PeoplePerHourScraper.name: PeoplePerHourScraper,
    CrowdWorksScraper.name: CrowdWorksScraper,
    FreelancermapScraper.name: FreelancermapScraper,
}
