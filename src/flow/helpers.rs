use jiff::ZonedDateTime; // to get date
use std::env;
use std::fs::File; // to create
use std::io::Write; // to write

// create markdown file (.md) with default frontmatter
pub fn create_md_file(filename: &str) -> Result<(), Box<dyn std::error::Error>> {
    let cwd = env::current_dir()?;
    let filepath = cwd.join(format!("{filename}.md"));

    let mut file = File::create(filepath)?;

    // front-matter
    let frontmatter =
        format!("---\ntitle: \"{filename}\"\ndata: \nstate: open\npriority: p1\ntags: []\n---\n");

    file.write_all(frontmatter.as_bytes())?;
    Ok(())
}

fn get_date() {
    let now = ZonedDateTime::now().date();
    let formatted_date = now.strftime("%d-%m-%Y").to_string();

    println!("{}", formatted_date);
}

fn main() {
    get_date();
}
